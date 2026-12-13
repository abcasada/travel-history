package com.adamcasada.travel.core

import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.core.text.NotificationTexts
import com.adamcasada.travel.core.text.ResultReporter
import com.adamcasada.travel.core.text.Sentences
import com.adamcasada.travel.core.text.TripResult
import com.adamcasada.travel.core.text.UploadRow
import com.adamcasada.travel.core.upload.FailureReason
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SentencesTest {
    private fun item(id: String = "1", trip: Long = 12, state: State = State.QUEUED, name: String = "IMG_$id.jpg") =
        QueuedUpload(localId = id, tripId = trip, file = id, size = 200, displayName = name, state = state)

    private fun failed(reason: FailureReason, detail: String = "", trip: Long = 12) =
        item(state = State.FAILED, trip = trip).copy(failure = reason.name, detail = detail)

    @Test
    fun `plain photo counts`() {
        assertEquals("1 photo", Sentences.photos(1))
        assertEquals("3 photos", Sentences.photos(3))
        assertEquals("0 photos", Sentences.photos(0))
    }

    @Test
    fun `every failure says what happened and what to do`() {
        for (reason in FailureReason.entries) {
            val text = Sentences.failure(failed(reason, detail = "the server's words."))
            assertTrue(text.endsWith("."), "$reason: $text")
            assertFalse(text.contains("!"), "$reason: $text")
            assertFalse(text.contains(".."), "$reason: $text")
        }
        assertTrue(Sentences.failure(failed(FailureReason.TRIP_UNAVAILABLE)).contains("trip 12"))
        assertTrue(Sentences.failure(failed(FailureReason.REJECTED, "photo too large")).contains("photo too large"))
        assertTrue(Sentences.failure(failed(FailureReason.LIMIT_REACHED, "limit 10")).contains("(limit 10)"))
    }

    @Test
    fun `an unknown failure still reads as a sentence`() {
        val text = Sentences.failure(item(state = State.FAILED).copy(failure = "FROM_A_NEWER_VERSION", detail = "boom"))
        assertEquals("This photo couldn't be added: boom. Retry it, or remove it.", text)
    }

    @Test
    fun `status lines for every state`() {
        assertEquals("Waiting to start.", Sentences.status(item()))
        assertEquals("Sending, 25%.", Sentences.status(item(state = State.SENDING).copy(sentBytes = 50)))
        assertTrue(Sentences.status(item(state = State.WAITING).copy(detail = "no network")).contains("(no network)"))
        assertEquals("Sent. The server is preparing the photo.", Sentences.status(item(state = State.PROCESSING)))
        assertEquals("Paused. Pair this phone again to continue.", Sentences.status(item(state = State.NEEDS_PAIRING)))
        assertEquals("Added to trip 12.", Sentences.status(item(state = State.DONE)))
    }

    @Test
    fun `percent stays within 0 and 100`() {
        assertEquals(0, Sentences.percent(item().copy(size = 0)))
        assertEquals(100, Sentences.percent(item().copy(sentBytes = 999)))
    }

    @Test
    fun `rows offer retry and remove only where they make sense`() {
        assertTrue(UploadRow.of(failed(FailureReason.PROCESSING_FAILED)).canRetry)
        assertFalse(UploadRow.of(failed(FailureReason.FILE_MISSING)).canRetry)
        assertFalse(UploadRow.of(item()).canRetry)
        assertTrue(UploadRow.of(item()).canRemove)
        assertFalse(UploadRow.of(item(state = State.SENDING)).canRemove)
        assertTrue(UploadRow.of(item(state = State.DONE)).canRemove)

        val sending = UploadRow.of(item(state = State.SENDING).copy(sentBytes = 100))
        assertEquals(50, sending.progress)
        assertNull(UploadRow.of(item()).progress)
        assertEquals("IMG_1.jpg to trip 12", sending.title)
        assertTrue(UploadRow.of(failed(FailureReason.REJECTED)).failed)
    }

    @Test
    fun `result texts for a batch`() {
        assertEquals(
            "3 photos added to trip 12",
            NotificationTexts.result(TripResult(12, added = 3, failed = 0, firstFailure = null)).title,
        )
        assertEquals(
            "1 photo added to trip 12",
            NotificationTexts.result(TripResult(12, added = 1, failed = 0, firstFailure = null)).title,
        )
        val one = NotificationTexts.result(TripResult(12, 0, 1, failed(FailureReason.REJECTED, "too large")))
        assertEquals("A photo couldn't be added to trip 12", one.title)
        assertTrue(one.body.contains("too large"))
        assertEquals(
            "2 photos couldn't be added to trip 12",
            NotificationTexts.result(TripResult(12, 0, 2, failed(FailureReason.REJECTED))).title,
        )
        val mixed = NotificationTexts.result(TripResult(12, 2, 1, failed(FailureReason.PROCESSING_FAILED)))
        assertEquals("2 photos added to trip 12, 1 couldn't be", mixed.title)
    }

    @Test
    fun `paused text says to pair again`() {
        assertTrue(NotificationTexts.paused().body.contains("pair it again"))
    }

    @Test
    fun `progress text names what is being sent`() {
        val one = NotificationTexts.progress(listOf(item(state = State.SENDING).copy(sentBytes = 100)))
        assertEquals("Sending a photo to trip 12", one.title)
        assertEquals("IMG_1.jpg, 50%", one.body)
        assertEquals(50, one.percent)

        val many = NotificationTexts.progress(
            listOf(item("1", state = State.DONE), item("2", state = State.SENDING), item("3"), item("4", state = State.NEEDS_PAIRING)),
        )
        assertEquals("Sending 2 photos", many.title)
        assertEquals("IMG_2.jpg, 0%", many.body)

        val waiting = NotificationTexts.progress(listOf(item(state = State.PROCESSING)))
        assertNull(waiting.percent)
        assertTrue(waiting.body.contains("waiting for the server"))
    }

    @Test
    fun `one result per trip once nothing is left to send, and never twice`() {
        val queue = UploadQueue(MemoryQueueStore())
        queue.addAll(
            listOf(
                item("1", trip = 12, state = State.DONE),
                item("2", trip = 12, state = State.FAILED).copy(failure = "REJECTED"),
                item("3", trip = 9, state = State.DONE),
                item("4", trip = 9, state = State.DONE),
            ),
        )

        val results = ResultReporter.collect(queue).sortedBy { it.tripId }

        assertEquals(listOf(9L, 12L), results.map { it.tripId })
        assertEquals(2, results[0].added)
        assertEquals(1, results[1].added)
        assertEquals(1, results[1].failed)
        assertEquals("2", results[1].firstFailure!!.localId)
        assertTrue(ResultReporter.collect(queue).isEmpty())
    }

    @Test
    fun `no result while more photos are still on their way`() {
        val queue = UploadQueue(MemoryQueueStore())
        queue.addAll(listOf(item("1", state = State.DONE), item("2", state = State.SENDING)))

        assertTrue(ResultReporter.collect(queue).isEmpty())
        assertFalse(queue.get("1")!!.reported)

        queue.update("2") { it.copy(state = State.DONE) }
        assertEquals(2, ResultReporter.collect(queue).single().added)
    }

    @Test
    fun `a paused queue still reports what already finished`() {
        val queue = UploadQueue(MemoryQueueStore())
        queue.addAll(listOf(item("1", state = State.DONE), item("2", state = State.NEEDS_PAIRING)))

        assertEquals(1, ResultReporter.collect(queue).single().added)
    }
}
