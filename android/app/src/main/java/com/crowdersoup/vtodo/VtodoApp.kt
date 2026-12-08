package com.crowdersoup.vtodo

import android.app.Application
import android.os.Build
import androidx.room.Room
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import com.crowdersoup.vtodo.data.SessionStore
import com.crowdersoup.vtodo.data.VtodoApi
import com.crowdersoup.vtodo.data.VtodoDatabase
import com.crowdersoup.vtodo.data.VtodoRepository
import com.crowdersoup.vtodo.notify.createReminderChannel
import com.crowdersoup.vtodo.work.SyncScheduler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

private val MIGRATION_1_2 = object : Migration(1, 2) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("ALTER TABLE tasks ADD COLUMN notes TEXT NOT NULL DEFAULT ''")
        db.execSQL("ALTER TABLE statuses ADD COLUMN name TEXT NOT NULL DEFAULT ''")
    }
}

private val MIGRATION_2_3 = object : Migration(2, 3) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("ALTER TABLE tasks ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
        db.execSQL("ALTER TABLE statuses ADD COLUMN color TEXT NOT NULL DEFAULT ''")
    }
}

private val MIGRATION_3_4 = object : Migration(3, 4) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("ALTER TABLE tasks ADD COLUMN recurrenceDays INTEGER")
        db.execSQL("ALTER TABLE tasks ADD COLUMN recurrenceFrom TEXT")
    }
}

private val MIGRATION_4_5 = object : Migration(4, 5) {
    override fun migrate(db: SupportSQLiteDatabase) {
        // Existing rows are all from the personal workspace; 0 stands for it
        // until the next sync fills in the real id.
        db.execSQL("ALTER TABLE tasks ADD COLUMN workspaceId INTEGER NOT NULL DEFAULT 0")
        db.execSQL("ALTER TABLE tasks ADD COLUMN workspaceName TEXT NOT NULL DEFAULT ''")
        // Slugs repeat across workspaces, so the key becomes (workspaceId, slug).
        db.execSQL(
            "CREATE TABLE statuses_new (" +
                "slug TEXT NOT NULL, id INTEGER NOT NULL, name TEXT NOT NULL, " +
                "sortOrder INTEGER NOT NULL, isDone INTEGER NOT NULL, color TEXT NOT NULL, " +
                "workspaceId INTEGER NOT NULL, PRIMARY KEY(workspaceId, slug))",
        )
        db.execSQL(
            "INSERT INTO statuses_new (slug, id, name, sortOrder, isDone, color, workspaceId) " +
                "SELECT slug, id, name, sortOrder, isDone, color, 0 FROM statuses",
        )
        db.execSQL("DROP TABLE statuses")
        db.execSQL("ALTER TABLE statuses_new RENAME TO statuses")
    }
}

private val MIGRATION_5_6 = object : Migration(5, 6) {
    override fun migrate(db: SupportSQLiteDatabase) {
        // Null is the Inbox. The next sync fills in projects and workspaces.
        db.execSQL("ALTER TABLE tasks ADD COLUMN projectId INTEGER")
        db.execSQL(
            "CREATE TABLE IF NOT EXISTS workspaces (" +
                "id INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, " +
                "canWrite INTEGER NOT NULL, position INTEGER NOT NULL, PRIMARY KEY(id))",
        )
        db.execSQL(
            "CREATE TABLE IF NOT EXISTS projects (" +
                "id INTEGER NOT NULL, workspaceId INTEGER NOT NULL, name TEXT NOT NULL, " +
                "color TEXT NOT NULL, isArchived INTEGER NOT NULL, PRIMARY KEY(id))",
        )
    }
}

private val MIGRATION_6_7 = object : Migration(6, 7) {
    override fun migrate(db: SupportSQLiteDatabase) {
        // The phone now keeps everyone's open tasks; until the next sync
        // replaces the rows, the ones it has are all yours.
        db.execSQL("ALTER TABLE tasks ADD COLUMN isMine INTEGER NOT NULL DEFAULT 1")
        db.execSQL("ALTER TABLE tasks ADD COLUMN assigneeName TEXT")
    }
}

private val MIGRATION_7_8 = object : Migration(7, 8) {
    override fun migrate(db: SupportSQLiteDatabase) {
        // Custom fields. Tasks get their values on the next sync.
        db.execSQL("ALTER TABLE tasks ADD COLUMN customFields TEXT NOT NULL DEFAULT '{}'")
        db.execSQL("ALTER TABLE tasks ADD COLUMN fieldReasons TEXT NOT NULL DEFAULT '{}'")
        db.execSQL(
            "CREATE TABLE IF NOT EXISTS `fields` (`id` INTEGER NOT NULL, `workspaceId` INTEGER NOT NULL, " +
                "`name` TEXT NOT NULL, `kind` TEXT NOT NULL, `options` TEXT NOT NULL, " +
                "`askReason` INTEGER NOT NULL, `sortOrder` INTEGER NOT NULL, PRIMARY KEY(`id`))",
        )
    }
}

private val MIGRATION_8_9 = object : Migration(8, 9) {
    override fun migrate(db: SupportSQLiteDatabase) {
        // Assigning from the phone. The next sync fills both in.
        db.execSQL("ALTER TABLE tasks ADD COLUMN assigneeId INTEGER")
        db.execSQL(
            "CREATE TABLE IF NOT EXISTS `assignees` (`workspaceId` INTEGER NOT NULL, `id` INTEGER NOT NULL, " +
                "`name` TEXT NOT NULL, `kind` TEXT NOT NULL, `position` INTEGER NOT NULL, " +
                "PRIMARY KEY(`workspaceId`, `id`))",
        )
    }
}

private val MIGRATION_9_10 = object : Migration(9, 10) {
    override fun migrate(db: SupportSQLiteDatabase) {
        // Dependencies (blocked by / blocks). The next sync fills them in.
        db.execSQL("ALTER TABLE tasks ADD COLUMN blockedBy TEXT NOT NULL DEFAULT '[]'")
        db.execSQL("ALTER TABLE tasks ADD COLUMN blocks TEXT NOT NULL DEFAULT '[]'")
        db.execSQL("ALTER TABLE tasks ADD COLUMN isBlocked INTEGER NOT NULL DEFAULT 0")
    }
}

/**
 * The app's shared objects. Made in Application.onCreate, so in every process
 * start: opening the app, a widget tap, a reminder, a background sync. Nothing
 * here may do slow work on the main thread. The session prefs open on their own
 * thread (SessionStore), Room opens its database on its first query, which runs
 * on Room's executor, and the HTTP client is built on the first request.
 */
class AppGraph(context: Application) {
    val sessionStore = SessionStore(context)
    val database: VtodoDatabase by lazy {
        Room.databaseBuilder(
            context,
            VtodoDatabase::class.java,
            "vtodo.db",
        ).addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4, MIGRATION_4_5, MIGRATION_5_6, MIGRATION_6_7, MIGRATION_7_8, MIGRATION_8_9,
            MIGRATION_9_10,
        ).build()
    }
    val repository: VtodoRepository by lazy {
        VtodoRepository(
            database,
            VtodoApi(),
            sessionStore,
            deviceName(),
            requestSync = { SyncScheduler.enqueueSoon(context) },
        )
    }
}

private fun deviceName(): String {
    val maker = Build.MANUFACTURER.orEmpty().replaceFirstChar { it.uppercase() }
    val model = Build.MODEL.orEmpty()
    return if (model.startsWith(maker, ignoreCase = true)) model else "$maker $model".trim()
}

class VtodoApp : Application() {
    lateinit var graph: AppGraph
        private set

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    override fun onCreate() {
        super.onCreate()
        // First, so a crash anywhere after this is reported.
        Telemetry.start(this)
        graph = AppGraph(this)
        // A binder call to the notification service, so off the main thread.
        // showReminder makes sure of the channel too.
        scope.launch { createReminderChannel(this@VtodoApp) }
        // Nothing else here. This runs for a widget tap, a reminder, or a
        // background sync too, and none of those should start a sync or
        // reschedule every reminder. Opening the app does that
        // (AppViewModel.onAppOpened).
    }
}
