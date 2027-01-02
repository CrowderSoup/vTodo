package com.crowdersoup.vtodo;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.os.Build;

/** Brings the tasks up to date every half an hour, and sends what was ticked off without a connection as soon as there is one. */
public final class SyncJob extends JobService {
    private static final int REGULAR = 1;
    private static final int SOON = 2;
    private static final long HALF_AN_HOUR = 30 * 60_000;
    private static final long A_MINUTE = 60_000;
    private static volatile boolean isWaiting;

    static void plan(Context context) {
        if (jobs(context).getPendingJob(REGULAR) != null) return;
        jobs(context).schedule(job(context, REGULAR).setPeriodic(HALF_AN_HOUR).setPersisted(true).build());
    }

    /** Whether something that the person ticked off still has to reach the server. */
    static void soon(Context context, boolean now) {
        isWaiting = now;
        if (!now) jobs(context).cancel(SOON);
        if (!now || jobs(context).getPendingJob(SOON) != null) return;
        // A minute, because a tick that the server is about to answer waits too.
        jobs(context).schedule(job(context, SOON).setMinimumLatency(A_MINUTE).setPersisted(true).build());
    }

    static void stop(Context context) {
        // The Kotlin app's job is in a namespace of WorkManager's, which cancelAll leaves alone.
        if (Build.VERSION.SDK_INT >= 34) jobs(context).cancelInAllNamespaces(); else jobs(context).cancelAll();
    }

    private static JobInfo.Builder job(Context context, int id) {
        return new JobInfo.Builder(id, new ComponentName(context, SyncJob.class)).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY);
    }

    private static JobScheduler jobs(Context context) {
        return context.getSystemService(JobScheduler.class);
    }

    @Override
    public boolean onStartJob(JobParameters job) {
        Orders.tell(Orders.REFRESH, Orders.object(), () -> jobFinished(job, job.getJobId() == SOON && isWaiting));
        return true;
    }

    /** Whatever the app still does is on disk, and the next job goes on with it. */
    @Override
    public boolean onStopJob(JobParameters job) {
        return job.getJobId() == SOON;
    }
}
