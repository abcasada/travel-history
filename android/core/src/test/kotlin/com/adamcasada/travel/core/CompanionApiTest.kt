package com.adamcasada.travel.core

import com.adamcasada.travel.core.api.ApiException
import com.adamcasada.travel.core.api.CompanionTrip
import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.userAgent
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.share.TripChoice
import com.adamcasada.travel.core.share.TripDates
import com.adamcasada.travel.core.share.TripField
import com.adamcasada.travel.core.share.TripPicker
import com.adamcasada.travel.core.share.TypedReason
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.IOException
import java.time.LocalDate
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The token's session and the trip list (D-390), and the picker's decisions. */
class CompanionApiTest {
    private val server = MockWebServer()
    private val fake = FakeUploadServer(chunkSize = 10)

    @Before
    fun setUp() {
        server.dispatcher = fake
        server.start()
    }

    @After
    fun tearDown() = server.close()

    private fun api(token: String = TOKEN) =
        UploadApi(Pairing(server.url("/").toString().trimEnd('/'), token), UploadApi.client(userAgent("test")))

    @Test
    fun `the session names the token's scopes and limits, and is the pairing check`() {
        val session = api().session()
        assertEquals("upl_AAAA", session.tokenPrefix)
        assertTrue(session.canListTrips)
        assertEquals(10, session.photoLimits.chunkBytes)
        assertEquals(listOf("GET companion/session"), fake.log)

        fake.scopes = listOf("photos")
        assertFalse(api().session().canListTrips)

        fake.revoked = true
        assertFailsWith<ApiException.Unauthorized> { api().session() }
    }

    @Test
    fun `a wrong token is refused`() {
        assertFailsWith<ApiException.Unauthorized> { api("upl_" + "B".repeat(43)).session() }
    }

    @Test
    fun `the trip list is read, and a token without the scope gets 403`() {
        assertEquals(listOf(CompanionTrip(12, "Synthetic trip", "2026-03-01", "2026-03-04")), api().trips())
        fake.scopes = listOf("photos")
        val error = assertFailsWith<ApiException.Rejected> { api().trips() }
        assertEquals(403, error.status)
    }

    @Test
    fun `the list request carries only the token`() {
        api().trips()
        val request = fake.recorded.single()
        assertEquals("Bearer $TOKEN", request.headers["Authorization"])
        assertEquals(null, request.url.query)
        assertEquals(null, request.body?.size?.takeIf { it > 0 })
    }

    // --- The picker's decisions ---------------------------------------------------------------

    private val today = LocalDate.of(2026, 3, 10)
    private val now = CompanionTrip(31, "Synthetic now", "2026-03-09", "2026-03-11")
    private val past = CompanionTrip(12, "Synthetic past", "2026-02-01", "2026-02-03")
    private val blank = CompanionTrip(40, "  ", "2026-01-01", "2026-01-01")

    @Test
    fun `a trip in progress is preselected, else the last one, else none`() {
        assertEquals(31L, (TripPicker.afterLoad(Result.success(listOf(now, past)), null, today) as TripField.Choose).selected)
        assertEquals(12L, (TripPicker.afterLoad(Result.success(listOf(now, past)), 12L, today) as TripField.Choose).selected)
        assertEquals(31L, (TripPicker.afterLoad(Result.success(listOf(now, past)), 99L, today) as TripField.Choose).selected)
        assertEquals(null, (TripPicker.afterLoad(Result.success(listOf(past, now)), null, today) as TripField.Choose).selected)
    }

    @Test
    fun `failures fall back to the typed number with the reason`() {
        assertEquals(
            TripField.Typed(TypedReason.PAIRED_BEFORE_LIST),
            TripPicker.afterLoad(Result.failure(ApiException.Rejected(403, "x")), null, today),
        )
        assertEquals(TripField.Typed(TypedReason.UNAVAILABLE), TripPicker.afterLoad(Result.failure(ApiException.ServerError(502)), null, today))
        assertEquals(
            TripField.Typed(TypedReason.UNAVAILABLE),
            TripPicker.afterLoad(Result.failure(ApiException.Network(IOException("x"))), null, today),
        )
        assertEquals(TripField.Typed(TypedReason.NO_TRIPS), TripPicker.afterLoad(Result.success(emptyList()), null, today))
    }

    @Test
    fun `in progress allows a day either side for time zones`() {
        assertTrue(TripPicker.inProgress(CompanionTrip(1, "a", "2026-03-11", "2026-03-12"), today))
        assertTrue(TripPicker.inProgress(CompanionTrip(1, "a", "2026-03-05", "2026-03-09"), today))
        assertFalse(TripPicker.inProgress(CompanionTrip(1, "a", "2026-03-12", "2026-03-13"), today))
        assertFalse(TripPicker.inProgress(CompanionTrip(1, "a", "2026-03-01", "2026-03-08"), today))
        assertFalse(TripPicker.inProgress(CompanionTrip(1, "a", "garbage", "2026-03-08"), today))
    }

    @Test
    fun `a trip without a title is named by its number`() {
        assertEquals(TripChoice(40, "Trip 40", "1 Jan 2026"), TripChoice.of(blank))
    }

    @Test
    fun `dates read naturally`() {
        assertEquals("4 Mar 2026", TripDates.label("2026-03-04", "2026-03-04"))
        assertEquals("3–9 Mar 2026", TripDates.label("2026-03-03", "2026-03-09"))
        assertEquals("28 Feb – 3 Mar 2026", TripDates.label("2026-02-28", "2026-03-03"))
        assertEquals("30 Dec 2025 – 2 Jan 2026", TripDates.label("2025-12-30", "2026-01-02"))
        assertEquals("4 Sep 2026", TripDates.label("2026-09-04", "2026-09-01")) // end before start: the start
        assertEquals("", TripDates.label("", "2026-01-01"))
    }
}
