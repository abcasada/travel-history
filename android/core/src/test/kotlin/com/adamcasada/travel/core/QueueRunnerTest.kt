package com.adamcasada.travel.core

import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.userAgent
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.queue.QueueRunner
import com.adamcasada.travel.core.queue.QueueStore
import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.core.upload.ByteArrayChunkSource
import com.adamcasada.travel.core.upload.ChunkedUploader
import com.adamcasada.travel.core.upload.Sleeper
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Before
import org.junit.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MemoryQueueStore : QueueStore {
    var text: String? = null

    override fun read() = text

    override fun write(text: String) {
        this.text = text
    }
}

class QueueRunnerTest {
    private val server = MockWebServer()
    private val fake = FakeUploadServer(chunkSize = 10)
    private val store = MemoryQueueStore()
    private val queue = UploadQueue(store)
    private val files = mutableMapOf(
        "a.bin" to ByteArray(25) { 1 },
        "b.bin" to ByteArray(12) { 2 },
    )
    private var now = 1_000_000L
    private val finished = mutableListOf<QueuedUpload>()
    private var cancelAfterProgress = Int.MAX_VALUE
    private var progressCalls = 0

    @Before
    fun setUp() {
        server.dispatcher = fake
        server.start()
        queue.add(item("1", "a.bin"))
        queue.add(item("2", "b.bin"))
    }

    @After
    fun tearDown() = server.close()

    private fun item(id: String, file: String) =
        QueuedUpload(localId = id, tripId = 12, file = file, size = files.getValue(file).size.toLong(), displayName = "IMG_$id.jpg")

    private fun runner(): QueueRunner {
        val api = UploadApi(Pairing(server.url("/").toString().trimEnd('/'), TOKEN), UploadApi.client(userAgent("test")))
        return QueueRunner(
            queue,
            ChunkedUploader(api, Sleeper { now += it }),
            sources = { q -> files[q.file]?.let { ByteArrayChunkSource(it) } },
            clock = { now },
            cancelled = { progressCalls >= cancelAfterProgress },
            onFinished = { finished += it },
            onProgress = { progressCalls++ },
        )
    }

    @Test
    fun `uploads everything in order and reports each result`() {
        val summary = runner().runOnce()

        assertEquals(QueueRunner.Summary(done = 2, failed = 0, unpaired = false, nextRunAt = null), summary)
        assertEquals(listOf("1", "2"), finished.map { it.localId })
        assertTrue(queue.all().all { it.state == State.DONE && it.mediaId != null })
        val uploads = fake.uploads.values.toList()
        assertContentEquals(files["a.bin"], uploads[0].data.toByteArray())
        assertContentEquals(files["b.bin"], uploads[1].data.toByteArray())
    }

    @Test
    fun `an outage ends the pass and asks to run again later`() {
        repeat(4) { fake.fault("PUT", "/chunks/0", 503) }

        val summary = runner().runOnce()

        val first = queue.get("1")!!
        assertEquals(State.WAITING, first.state)
        assertEquals(1, first.attempts)
        assertTrue(first.uploadId != null)
        assertEquals(State.QUEUED, queue.get("2")!!.state)
        assertEquals(first.notBefore, summary.nextRunAt)
        assertTrue(queue.runnable(now).none { it.localId == "1" })

        now = first.notBefore
        assertEquals(2, runner().runOnce().done)
        assertEquals(2, fake.uploads.size) // the first upload was resumed, not started again
    }

    @Test
    fun `a refused token pauses everything until pairing again`() {
        fake.revoked = true

        val summary = runner().runOnce()

        assertTrue(summary.unpaired)
        assertNull(summary.nextRunAt)
        assertTrue(queue.all().all { it.state == State.NEEDS_PAIRING })
        assertTrue(queue.runnable(now).isEmpty())

        fake.revoked = false
        queue.resumeAfterPairing()
        assertTrue(queue.all().all { it.state == State.QUEUED && it.uploadId == null })
        assertEquals(2, runner().runOnce().done)
    }

    @Test
    fun `a missing local copy fails that item only`() {
        files.remove("a.bin")

        val summary = runner().runOnce()

        assertEquals(1, summary.failed)
        assertEquals(1, summary.done)
        assertEquals("FILE_MISSING", queue.get("1")!!.failure)
    }

    @Test
    fun `an interrupted run resumes the same upload without resending`() {
        cancelAfterProgress = 1

        runner().runOnce()
        val interrupted = queue.get("1")!!
        assertEquals(State.SENDING, interrupted.state)
        assertEquals(10, interrupted.sentBytes)

        cancelAfterProgress = Int.MAX_VALUE
        runner().runOnce()
        val chunkPuts = fake.log.filter { it.startsWith("PUT photos/uploads/${interrupted.uploadId}") }
        assertEquals(3, chunkPuts.size)
        assertEquals(State.DONE, queue.get("1")!!.state)
    }

    @Test
    fun `slow processing is looked at again later`() {
        fake.processingPolls = 10_000

        val summary = runner().runOnce()

        assertTrue(queue.all().all { it.state == State.PROCESSING && it.completed })
        // Polling the second photo took longer than the first one's minute: it's due already.
        assertEquals(maxOf(queue.all().minOf { it.notBefore }, now), summary.nextRunAt)
    }

    @Test
    fun `the queue survives a new process and ignores a damaged file`() {
        queue.update("1") { it.copy(uploadId = "u-1", sentBytes = 10, state = State.SENDING) }

        assertEquals("u-1", UploadQueue(store).get("1")!!.uploadId)

        store.text = "{damaged"
        assertTrue(UploadQueue(store).all().isEmpty())
    }
}
