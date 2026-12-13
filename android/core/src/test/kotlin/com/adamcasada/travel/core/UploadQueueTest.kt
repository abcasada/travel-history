package com.adamcasada.travel.core

import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadQueue
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class UploadQueueTest {
    private val store = MemoryQueueStore()
    private val queue = UploadQueue(store)

    private fun item(id: String, state: State = State.QUEUED) =
        QueuedUpload(localId = id, tripId = 1, file = id, size = 10, displayName = "$id.jpg", state = state)

    @Test
    fun `listeners hear every change until removed`() {
        var calls = 0
        val stop = queue.addListener { calls++ }

        queue.add(item("1"))
        queue.addAll(listOf(item("2"), item("3")))
        queue.update("1") { it.copy(sentBytes = 5) }
        queue.update("nope") { it }
        queue.remove("3")
        queue.resumeAfterPairing()
        assertEquals(5, calls)

        stop()
        queue.add(item("4"))
        assertEquals(5, calls)
    }

    @Test
    fun `adding a duplicate id is refused and changes nothing`() {
        queue.add(item("1"))

        assertFailsWith<IllegalArgumentException> { queue.addAll(listOf(item("2"), item("1"))) }
        assertFailsWith<IllegalArgumentException> { queue.addAll(listOf(item("2"), item("2"))) }

        assertEquals(listOf("1"), queue.all().map { it.localId })
    }

    @Test
    fun `an item saved by an older version without the reported flag still loads`() {
        store.text = """{"version":1,"items":[{"localId":"1","tripId":1,"file":"1","size":10,"displayName":"a.jpg","state":"DONE"}]}"""

        assertFalse(queue.all().single().reported)
        assertEquals(listOf("1"), queue.unreported().map { it.localId })
    }

    @Test
    fun `the queue has something to run until every item is finished or paused`() {
        queue.addAll(listOf(item("1", State.DONE), item("2", State.NEEDS_PAIRING), item("3", State.FAILED)))
        assertFalse(queue.hasRunnable())

        queue.add(item("4", State.WAITING))
        assertTrue(queue.hasRunnable())
    }

    @Test
    fun `done rows are cleared, failed ones stay`() {
        queue.addAll(listOf(item("1", State.DONE), item("2", State.FAILED), item("3")))

        assertEquals(1, queue.clearDone())
        assertEquals(0, queue.clearDone())
        assertEquals(listOf("2", "3"), queue.all().map { it.localId })
    }
}

class RunnerKindTest {
    @Test
    fun `Android 14 and later use the user-initiated job, earlier versions expedited work`() {
        assertEquals(com.adamcasada.travel.core.queue.RunnerKind.EXPEDITED_WORK, com.adamcasada.travel.core.queue.RunnerKind.forSdk(26))
        assertEquals(com.adamcasada.travel.core.queue.RunnerKind.EXPEDITED_WORK, com.adamcasada.travel.core.queue.RunnerKind.forSdk(33))
        assertEquals(com.adamcasada.travel.core.queue.RunnerKind.USER_INITIATED_JOB, com.adamcasada.travel.core.queue.RunnerKind.forSdk(34))
        assertEquals(com.adamcasada.travel.core.queue.RunnerKind.USER_INITIATED_JOB, com.adamcasada.travel.core.queue.RunnerKind.forSdk(36))
    }
}
