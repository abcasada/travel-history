package com.adamcasada.travel.core

import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.userAgent
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.QueueRunner
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.RunDecision
import com.adamcasada.travel.core.queue.UploadEngine
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.core.text.ResultReporter
import com.adamcasada.travel.core.upload.RetryPolicy
import com.adamcasada.travel.core.upload.Sleeper
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The two job runners call only the engine; this is their scheduling logic against a fake server. */
class UploadEngineTest {
    private val server = MockWebServer()
    private val fake = FakeUploadServer(chunkSize = 10)
    private lateinit var dir: File
    private val queue = UploadQueue(MemoryQueueStore())
    private var now = 5_000_000L
    private var ids = 0
    private lateinit var manager: UploadManager
    private lateinit var engine: UploadEngine
    private lateinit var pairing: Pairing
    private var stopAfterProgress = Int.MAX_VALUE
    private var progress = 0

    @Before
    fun setUp() {
        dir = createTempDirectory("engine-test").toFile()
        server.dispatcher = fake
        server.start()
        pairing = Pairing(server.url("/").toString().trimEnd('/'), TOKEN)
        manager = UploadManager(queue, FileOutbox(File(dir, "outbox")), clock = { now }, newId = { "id-${++ids}" })
        engine = UploadEngine(
            manager,
            apiFor = { UploadApi(it, UploadApi.client(userAgent("test"))) },
            clock = { now },
            sleeper = Sleeper { now += it },
            policy = RetryPolicy(),
        )
    }

    @After
    fun tearDown() {
        server.close()
        dir.deleteRecursively()
    }

    private fun share(trip: Long = 12, vararg sizes: Int) {
        manager.enqueue(trip, sizes.map { manager.stage("IMG.jpg", ByteArray(it) { 3 }.inputStream()) })
    }

    private fun run(pairing: Pairing? = this.pairing) =
        engine.runOnce(pairing, cancelled = { progress >= stopAfterProgress }, onProgress = { progress++ })

    @Test
    fun `everything uploads, the copies go, and nothing is scheduled`() {
        share(12, 25, 12)

        val result = run()

        assertEquals(RunDecision.Idle, result.decision)
        assertEquals(2, result.summary.done)
        assertTrue(queue.all().all { it.state == State.DONE })
        assertTrue(queue.all().all { manager.source(it) == null })
        assertNull(result.decision.delayMillis(now))
    }

    @Test
    fun `an outage asks to run again when the wait ends`() {
        share(12, 25)
        repeat(4) { fake.fault("PUT", "/chunks/0", 503) }

        val result = run()

        val decision = result.decision as RunDecision.RunAgainAt
        assertEquals(queue.all().single().notBefore, decision.at)
        assertTrue(decision.at > now - 1)
        assertEquals(decision.at - now, decision.delayMillis(now))
        // The run waited in-run (1 + 2 + 4 s) before giving up, then asked for 60 s more.
        assertEquals(60_000L, queue.all().single().notBefore - now)
        // Nothing is notified while the photo is still waiting.
        assertTrue(ResultReporter.collect(queue).isEmpty())
    }

    @Test
    fun `a retry time that already passed runs at once`() {
        assertEquals(0L, RunDecision.RunAgainAt(now - 5).delayMillis(now))
    }

    @Test
    fun `a stop signal mid-upload leaves it resumable and asks to run soon`() {
        share(12, 25)
        stopAfterProgress = 1

        val result = run()

        assertEquals(RunDecision.Interrupted, result.decision)
        assertEquals(RunDecision.INTERRUPTED_DELAY_MS, result.decision.delayMillis(now))
        val item = queue.all().single()
        assertEquals(State.SENDING, item.state)
        assertEquals(10, item.sentBytes)

        stopAfterProgress = Int.MAX_VALUE
        assertEquals(RunDecision.Idle, run().decision)
        assertEquals(1, fake.uploads.size)
    }

    @Test
    fun `a stop signal after the work is done needs no second run`() {
        share(12, 5)
        stopAfterProgress = 0

        val result = engine.runOnce(pairing, cancelled = { true }, onProgress = {})

        // Cancelled before anything was sent: still waiting, so it runs again soon.
        assertEquals(RunDecision.Interrupted, result.decision)

        stopAfterProgress = Int.MAX_VALUE
        queue.all().forEach { queue.update(it.localId) { i -> i.copy(state = State.DONE) } }
        assertEquals(RunDecision.Idle, engine.runOnce(pairing, cancelled = { true }, onProgress = {}).decision)
    }

    @Test
    fun `a refused token pauses everything and schedules nothing`() {
        share(12, 25, 12)
        fake.revoked = true

        val result = run()

        assertEquals(RunDecision.NeedsPairing, result.decision)
        assertNull(result.decision.delayMillis(now))
        assertTrue(queue.all().all { it.state == State.NEEDS_PAIRING })

        fake.revoked = false
        queue.resumeAfterPairing()
        assertEquals(RunDecision.Idle, run().decision)
    }

    @Test
    fun `not paired at all pauses the queue without any request`() {
        share(12, 25)

        val result = run(pairing = null)

        assertEquals(RunDecision.NeedsPairing, result.decision)
        assertTrue(fake.log.isEmpty())
        assertEquals(State.NEEDS_PAIRING, queue.all().single().state)
    }

    @Test
    fun `an unknown trip fails the photo, keeps its copy and can be retried`() {
        share(99, 25)

        val result = run()

        assertEquals(RunDecision.Idle, result.decision)
        val item = queue.all().single()
        assertEquals(State.FAILED, item.state)
        assertEquals("TRIP_UNAVAILABLE", item.failure)
        assertTrue(manager.source(item) != null)

        val report = ResultReporter.collect(queue).single()
        assertEquals(0, report.added)
        assertEquals(1, report.failed)

        assertTrue(manager.retry(item.localId))
        assertEquals(State.QUEUED, queue.get(item.localId)!!.state)
    }

    @Test
    fun `a photo the server is still processing is looked at again`() {
        share(12, 25)
        fake.processingPolls = 10_000

        val result = run()

        val decision = result.decision as RunDecision.RunAgainAt
        assertEquals(State.PROCESSING, queue.all().single().state)
        assertTrue(decision.at >= now)
    }

    @Test
    fun `the decision rules`() {
        val waiting = QueueRunner.Summary(0, 0, unpaired = false, nextRunAt = 9_000)
        assertEquals(RunDecision.RunAgainAt(9_000), RunDecision.of(waiting, stopped = false))
        assertEquals(RunDecision.Interrupted, RunDecision.of(waiting, stopped = true))
        assertEquals(RunDecision.NeedsPairing, RunDecision.of(QueueRunner.Summary(0, 0, true, null), stopped = true))
        assertEquals(RunDecision.Idle, RunDecision.of(QueueRunner.Summary(1, 0, false, null), stopped = false))
    }
}
