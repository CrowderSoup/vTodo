package com.crowdersoup.vtodo

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TelemetryTest {
    @Test
    fun offWithoutADsn() {
        assertFalse(Telemetry.enabled(""))
        assertFalse(Telemetry.enabled("  "))
        assertTrue(Telemetry.enabled("https://key@errors.crowder.cloud/7"))
    }

    @Test
    fun releaseIsTheVersionWithoutTheBuildNumber() {
        assertEquals("vtodo-android@0.4.2", Telemetry.release("0.4.2 (118)"))
    }

    @Test
    fun traceHeadersGoOnlyToTheVtodoServer() {
        // Sentry's PropagationTargetsUtils: a substring, or a whole-URL regex match.
        fun matches(url: String) = Telemetry.TRACE_TARGETS.any { url.contains(it) || Regex(it).matches(url) }
        assertTrue(matches("https://vtodo.crowdersoup.com/api/v1/tasks/"))
        assertFalse(matches("https://oauth2.googleapis.com/token"))
        assertFalse(matches("http://192.0.2.10:8000/api/v1/tasks/"))
        assertFalse(matches("https://vtodo.crowdersoup.com.evil.test/"))
    }
}
