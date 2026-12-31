package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.data.PendingSignIn
import com.crowdersoup.vtodo.data.VtodoApiException
import com.crowdersoup.vtodo.data.antigenPage
import com.crowdersoup.vtodo.data.challengeOf
import com.crowdersoup.vtodo.data.codeFrom
import com.crowdersoup.vtodo.data.randomText
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class AntigenSignInTest {
    private val pending = PendingSignIn(
        baseUrl = "https://vtodo.example.com",
        clientId = "vtodo-android",
        tokenEndpoint = "https://id.example.com/token",
        state = "the-state",
        nonce = "the-nonce",
        // The example of RFC 7636, appendix B.
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
    )

    @Test
    fun challengeIsTheOneOfTheStandard() {
        assertEquals("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", challengeOf(pending.verifier))
    }

    @Test
    fun randomTextIsLongEnoughForAVerifierAndNeverTheSame() {
        assertEquals(43, randomText().length)
        assertNotEquals(randomText(), randomText())
    }

    @Test
    fun pageAsksForACodeAndKeepsTheVerifierSecret() {
        val page = antigenPage("https://id.example.com/authorize", pending)
        val url = page.toHttpUrl()
        assertEquals("vtodo-android", url.queryParameter("client_id"))
        assertEquals("com.crowdersoup.vtodo://signed-in", url.queryParameter("redirect_uri"))
        assertEquals("code", url.queryParameter("response_type"))
        assertEquals("the-state", url.queryParameter("state"))
        assertEquals("the-nonce", url.queryParameter("nonce"))
        assertEquals("S256", url.queryParameter("code_challenge_method"))
        assertEquals(false, pending.verifier in page)
    }

    @Test
    fun codeIsReadOnlyForThisSignIn() {
        assertEquals("a b", codeFrom("com.crowdersoup.vtodo://signed-in?code=a%20b&state=the-state", pending))
        for (bad in listOf("?code=x&state=other", "?code=x", "", "?state=the-state", "?error=access_denied&state=the-state")) {
            assertThrows(VtodoApiException::class.java) { codeFrom("com.crowdersoup.vtodo://signed-in$bad", pending) }
        }
    }
}
