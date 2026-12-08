package com.adamcasada.travel.core

import com.adamcasada.travel.core.pairing.PairLink
import com.adamcasada.travel.core.pairing.PairLinkException
import com.adamcasada.travel.core.pairing.PairLinkException.Reason
import com.adamcasada.travel.core.pairing.Pairing
import org.junit.Test
import java.net.URLEncoder
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class PairLinkTest {
    /** The way the server builds it: `urlencode({'server': …, 'token': …})`. */
    private fun link(server: String, token: String = TOKEN) =
        "com.adamcasada.travel:/pair?server=${URLEncoder.encode(server, "UTF-8")}&token=${URLEncoder.encode(token, "UTF-8")}"

    private fun reason(text: String, debug: Boolean = false) =
        assertFailsWith<PairLinkException> { PairLink.parse(text, debug) }.reason

    @Test
    fun `parses the server's link`() {
        val pairing = PairLink.parse(link("https://travel.example.org"), allowLanCleartext = false)

        assertEquals(Pairing("https://travel.example.org", TOKEN), pairing)
        assertEquals("https://travel.example.org/api/v1/", pairing.apiBase)
        assertEquals("travel.example.org", pairing.host)
    }

    @Test
    fun `keeps a port and a path prefix, drops a trailing slash, lowercases the host`() {
        assertEquals(
            "https://travel.example.org:8443/x",
            PairLink.parse(link("https://Travel.Example.org:8443/x/"), false).server,
        )
    }

    @Test
    fun `accepts the hand-typed double-slash form and surrounding whitespace`() {
        val text = "  com.adamcasada.travel://pair?server=https%3A%2F%2Ft.example.org&token=$TOKEN\n"
        assertEquals("https://t.example.org", PairLink.parse(text, false).server)
    }

    @Test
    fun `the first value of a repeated parameter wins`() {
        val text = link("https://a.example.org") + "&server=https%3A%2F%2Fevil.example.com"
        assertEquals("https://a.example.org", PairLink.parse(text, false).server)
    }

    @Test
    fun `refuses what isn't a pairing link`() {
        assertEquals(Reason.NOT_A_PAIR_LINK, reason("https://travel.example.org/pair?token=$TOKEN"))
        assertEquals(Reason.NOT_A_PAIR_LINK, reason("com.adamcasada.travel:/oauth2redirect?code=1"))
        assertEquals(Reason.NOT_A_PAIR_LINK, reason("not a link at all"))
        assertEquals(Reason.NOT_A_PAIR_LINK, reason(""))
    }

    @Test
    fun `refuses a bad server`() {
        assertEquals(Reason.BAD_SERVER, reason("com.adamcasada.travel:/pair?token=$TOKEN"))
        assertEquals(Reason.BAD_SERVER, reason(link("ftp://travel.example.org")))
        assertEquals(Reason.BAD_SERVER, reason(link("https://user:pw@travel.example.org")))
        assertEquals(Reason.BAD_SERVER, reason(link("https://travel.example.org/?next=1")))
        assertEquals(Reason.BAD_SERVER, reason(link("https://travel.example.org/#x")))
        assertEquals(Reason.BAD_SERVER, reason(link("travel.example.org")))
    }

    @Test
    fun `refuses a bad token`() {
        assertEquals(Reason.BAD_TOKEN, reason(link("https://t.example.org", "upl_short")))
        assertEquals(Reason.BAD_TOKEN, reason(link("https://t.example.org", "trk_" + "A".repeat(43))))
        assertEquals(Reason.BAD_TOKEN, reason(link("https://t.example.org", TOKEN + "A")))
        assertEquals(Reason.BAD_TOKEN, reason("com.adamcasada.travel:/pair?server=https%3A%2F%2Ft.example.org"))
    }

    @Test
    fun `plain HTTP only in debug builds and only to a private address or LAN name`() {
        assertEquals(Reason.CLEARTEXT, reason(link("http://192.168.1.20:5173"), debug = false))
        assertEquals(Reason.CLEARTEXT, reason(link("http://travel.example.org"), debug = true))
        assertEquals(Reason.CLEARTEXT, reason(link("http://8.8.8.8"), debug = true))
        assertEquals("http://192.168.1.20:8780", PairLink.parse(link("http://192.168.1.20:8780"), true).server)
        assertEquals("http://server.lan:8780", PairLink.parse(link("http://server.lan:8780"), true).server)
    }

    @Test
    fun `private hosts`() {
        for (host in listOf(
            "10.0.0.1", "127.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.0.10", "169.254.1.1",
            "100.64.0.1", "100.127.1.1", "[fd00::1]", "[::1]", "[fe80::1]", "homeserver", "box.local", "nas.home.arpa",
            "x.internal",
        )) {
            assertTrue(PairLink.isPrivateHost(host), host)
        }
        for (host in listOf(
            "8.8.8.8", "172.32.0.1", "192.169.0.1", "100.128.0.1", "[2001:db8::1]", "example.org", "local.example.org",
            "999.1.1.1", "[::ffff:8.8.8.8]",
        )) {
            assertFalse(PairLink.isPrivateHost(host), host)
        }
    }

    @Test
    fun `toString never shows the token`() {
        val text = Pairing("https://t.example.org", TOKEN).toString()

        assertFalse(TOKEN in text)
        assertTrue("upl_AAAA" in text)
    }
}
