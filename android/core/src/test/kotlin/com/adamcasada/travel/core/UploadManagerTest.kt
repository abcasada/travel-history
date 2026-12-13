package com.adamcasada.travel.core

import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.File
import java.io.IOException
import kotlin.io.path.createTempDirectory
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class UploadManagerTest {
    private lateinit var dir: File
    private lateinit var outbox: FileOutbox
    private val queue = UploadQueue(MemoryQueueStore())
    private var now = 100_000_000_000L
    private var ids = 0
    private lateinit var manager: UploadManager

    @Before
    fun setUp() {
        dir = createTempDirectory("manager-test").toFile()
        outbox = FileOutbox(File(dir, "outbox"))
        manager = UploadManager(queue, outbox, clock = { now }, newId = { "id-${++ids}" })
    }

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun stage(name: String = "IMG_1.jpg", size: Int = 20) = manager.stage(name, ByteArray(size) { 1 }.inputStream())

    @Test
    fun `staged files are queued for the chosen trip and keep their name only on the phone`() {
        val a = stage("IMG_1.jpg")
        val b = stage("IMG_2.jpg", size = 30)

        manager.enqueue(12, listOf(a, b))

        val items = queue.all()
        assertEquals(listOf("IMG_1.jpg", "IMG_2.jpg"), items.map { it.displayName })
        assertTrue(items.all { it.tripId == 12L && it.state == State.QUEUED && it.createdAt == now })
        assertEquals(listOf(20L, 30L), items.map { it.size })
        assertNotNull(manager.source(items[0]))
        // The name of the copy is the local id, not the photo's name.
        assertEquals(setOf("id-1", "id-2"), outbox.names().toSet())
    }

    @Test
    fun `discarding a share deletes the staged copies`() {
        val staged = listOf(stage(), stage())

        manager.discard(staged)

        assertTrue(outbox.names().isEmpty())
        assertTrue(queue.all().isEmpty())
    }

    @Test
    fun `an empty file can't be staged`() {
        assertFailsWith<IOException> { manager.stage("empty.jpg", ByteArray(0).inputStream()) }
        assertTrue(outbox.names().isEmpty())
    }

    @Test
    fun `a blank name becomes photo, and a long one is cut`() {
        assertEquals("photo", stage("  ").displayName)
        assertEquals(120, stage("x".repeat(300)).displayName.length)
    }

    @Test
    fun `a finished upload loses its copy, a failed one keeps it for Retry`() {
        manager.enqueue(12, listOf(stage(), stage()))
        val (first, second) = queue.all()

        manager.onFinished(first.copy(state = State.DONE))
        manager.onFinished(second.copy(state = State.FAILED, failure = "REJECTED"))

        assertNull(manager.source(first))
        assertNotNull(manager.source(second))
    }

    @Test
    fun `remove deletes the row and its copy`() {
        manager.enqueue(12, listOf(stage()))
        val item = queue.all().single()

        manager.remove(item.localId)
        manager.remove(item.localId)

        assertTrue(queue.all().isEmpty())
        assertTrue(outbox.names().isEmpty())
    }

    @Test
    fun `retry starts a failed item afresh and ignores the others`() {
        manager.enqueue(12, listOf(stage(), stage()))
        val (failed, other) = queue.all()
        queue.update(failed.localId) {
            it.copy(state = State.FAILED, failure = "PROCESSING_FAILED", detail = "x", uploadId = "u", attempts = 3, reported = true)
        }

        assertTrue(manager.retry(failed.localId))
        assertFalse(manager.retry(other.localId + "-nope"))

        val again = queue.get(failed.localId)!!
        assertEquals(State.QUEUED, again.state)
        assertNull(again.uploadId)
        assertEquals("", again.failure)
        assertEquals(0, again.attempts)
        assertFalse(again.reported)
        assertFalse(manager.retry(other.localId))
    }

    @Test
    fun `sweep drops orphan copies and old finished rows`() {
        manager.enqueue(12, listOf(stage(), stage()))
        val (done, waiting) = queue.all()
        queue.update(done.localId) { it.copy(state = State.DONE, createdAt = now - 8L * 24 * 3_600_000) }
        outbox.save("orphan", ByteArray(5).inputStream())
        File(dir, "outbox").listFiles()!!.forEach { it.setLastModified(now - 2 * 3_600_000) }

        manager.sweep()

        assertEquals(listOf(waiting.localId), queue.all().map { it.localId })
        assertEquals(listOf(waiting.localId), outbox.names())
    }

    @Test
    fun `clearing finished removes only the added ones`() {
        manager.enqueue(12, listOf(stage(), stage(), stage()))
        val items = queue.all()
        queue.update(items[0].localId) { it.copy(state = State.DONE) }
        queue.update(items[1].localId) { it.copy(state = State.FAILED) }

        assertEquals(1, manager.clearDone())

        assertEquals(listOf(State.FAILED, State.QUEUED), queue.all().map { it.state })
    }
}
