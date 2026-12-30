import org.gradle.api.DefaultTask
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.file.RegularFileProperty
import org.gradle.api.tasks.InputFile
import org.gradle.api.tasks.OutputDirectory
import org.gradle.api.tasks.TaskAction

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
}

fun releaseSecret(name: String): String? =
    providers.gradleProperty(name).orElse(providers.environmentVariable(name)).orNull?.takeIf { it.isNotBlank() }

// CI builds number themselves by the workflow run (Forgejo sets
// GITHUB_RUN_NUMBER, which only goes up), so each APK installs as a newer
// update of the last. Local builds stay at the floor and can't update over a
// CI build; uninstall first, or pass -PvtodoBuildNumber=<n>.
// The last hand-set versionCode. Build numbers start above it.
val minVersionCode = 6
val buildNumber: Int = providers.gradleProperty("vtodoBuildNumber")
    .orElse(providers.environmentVariable("GITHUB_RUN_NUMBER"))
    .orNull?.toIntOrNull()?.coerceAtLeast(minVersionCode) ?: minVersionCode

android {
    namespace = "com.crowdersoup.vtodo"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.crowdersoup.vtodo"
        minSdk = 26
        targetSdk = 36
        versionCode = buildNumber
        versionName = "0.4.2 ($buildNumber)"

        // GlitchTip DSN (errors.crowder.cloud, project vtodo-android). Only CI
        // release builds get one, so local and debug builds report nothing.
        val sentryDsn = releaseSecret("VTODO_SENTRY_DSN").orEmpty()
        buildConfigField("String", "SENTRY_DSN", "\"$sentryDsn\"")
    }

    signingConfigs {
        getByName("debug") {
            storeFile = file("debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
        // The committed debug key is public, so nothing built with it should be
        // handed out. Release builds are signed with a key that lives only in
        // CI secrets or ~/.gradle/gradle.properties (see README, Android).
        if (releaseSecret("VTODO_RELEASE_KEYSTORE") != null) {
            create("release") {
                storeFile = file(releaseSecret("VTODO_RELEASE_KEYSTORE")!!)
                storePassword = releaseSecret("VTODO_RELEASE_KEYSTORE_PASSWORD")
                keyAlias = releaseSecret("VTODO_RELEASE_KEY_ALIAS")
                keyPassword = releaseSecret("VTODO_RELEASE_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

}

// The website owns the mark, and vSuite's shared tokens own the palette. This
// copies worker/static/logo.png into the launcher icon and writes the color constants
// from worker/static/vendor/vsuite-theme/tokens.css (vJournal's packages/theme, which
// the website loads), so the app cannot keep a second copy that drifts.
val syncBrand = tasks.register<SyncBrandTask>("syncBrand") {
    cssFile.set(rootProject.file("../worker/static/vendor/vsuite-theme/tokens.css"))
    logoFile.set(rootProject.file("../worker/static/logo.png"))
    resDir.set(layout.buildDirectory.dir("generated/brand/res"))
    kotlinDir.set(layout.buildDirectory.dir("generated/brand/kotlin"))
}

androidComponents {
    onVariants { variant ->
        variant.sources.kotlin?.addGeneratedSourceDirectory(syncBrand, SyncBrandTask::kotlinDir)
        variant.sources.res?.addGeneratedSourceDirectory(syncBrand, SyncBrandTask::resDir)
    }
}

abstract class SyncBrandTask : DefaultTask() {
    @get:InputFile
    abstract val cssFile: RegularFileProperty

    @get:InputFile
    abstract val logoFile: RegularFileProperty

    @get:OutputDirectory
    abstract val resDir: DirectoryProperty

    @get:OutputDirectory
    abstract val kotlinDir: DirectoryProperty

    @TaskAction
    fun generate() {
        val css = cssFile.get().asFile.readText()
        fun block(marker: String): String {
            val start = css.indexOf(marker)
            if (start < 0) error("tokens.css has no $marker block")
            val open = css.indexOf('{', start)
            val close = css.indexOf('}', open)
            if (open < 0 || close < 0) error("tokens.css block $marker is not closed")
            return css.substring(open + 1, close)
        }
        fun hex(source: String, variable: String): String {
            val match = Regex("""${Regex.escape(variable)}\s*:\s*(#[0-9A-Fa-f]{6})""").find(source)
                ?: error("tokens.css is missing $variable")
            return match.groupValues[1].uppercase()
        }
        val light = block(":root")
        // The dark block the page's data-theme="dark" uses (tokens.css keeps the
        // device-dark block the same; its test checks).
        val dark = block(":root[data-theme=\"dark\"]")
        // The palette tokens (vJournal's names), not the aliases built on them.
        val pairs = listOf(
            "bg" to "--paper",
            "bg_elevated" to "--paper-2",
            "card" to "--card",
            "text" to "--ink",
            "text_soft" to "--ink-soft",
            "text_subtle" to "--ink-subtle",
            "line" to "--line",
            "line_soft" to "--line-soft",
            "box_line" to "--box-line",
            "accent" to "--teal",
            "accent_strong" to "--teal-strong",
            "accent_soft" to "--teal-soft",
            "on_accent" to "--on-teal",
            "copper" to "--copper",
            "marigold" to "--marigold",
            "marigold_soft" to "--marigold-soft",
            "marigold_ink" to "--marigold-ink",
            "success" to "--success",
            "success_soft" to "--success-soft",
            "danger" to "--danger",
            "danger_soft" to "--danger-soft",
        )
        val colors = pairs.map { (key, variable) -> key to hex(light, variable) } +
            pairs.map { (key, variable) -> "dark_$key" to hex(dark, variable) }

        val res = resDir.get().asFile
        val drawable = res.resolve("drawable-nodpi")
        drawable.mkdirs()
        logoFile.get().asFile.copyTo(drawable.resolve("ic_brand_logo.png"), overwrite = true)
        val values = res.resolve("values")
        values.mkdirs()
        values.resolve("brand_colors.xml").writeText(
            buildString {
                appendLine("""<?xml version="1.0" encoding="utf-8"?>""")
                appendLine("<resources>")
                colors.forEach { (name, value) ->
                    appendLine("""    <color name="brand_$name">$value</color>""")
                }
                appendLine("</resources>")
            },
        )

        val packageDir = kotlinDir.get().asFile.resolve("com/crowdersoup/vtodo/brand")
        packageDir.mkdirs()
        packageDir.resolve("Brand.kt").writeText(
            buildString {
                appendLine("package com.crowdersoup.vtodo.brand")
                appendLine()
                appendLine("// Generated from worker/static/vendor/vsuite-theme/tokens.css by syncBrand. Do not edit.")
                appendLine("object Brand {")
                colors.forEach { (name, value) ->
                    appendLine("    const val ${name.uppercase()} = 0xFF${value.removePrefix("#")}L")
                }
                appendLine("}")
            },
        )
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.glance.appwidget)
    implementation(libs.androidx.room.runtime)
    implementation(libs.androidx.room.ktx)
    ksp(libs.androidx.room.compiler)
    implementation(libs.androidx.work.runtime.ktx)
    implementation(libs.androidx.security.crypto)
    implementation(libs.androidx.credentials)
    implementation(libs.androidx.credentials.play.services)
    implementation(libs.google.id)
    implementation(libs.okhttp)
    implementation(libs.sentry.android.core)
    implementation(libs.sentry.okhttp)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)

    testImplementation(libs.junit)
    debugImplementation(libs.androidx.compose.ui.tooling)
}
