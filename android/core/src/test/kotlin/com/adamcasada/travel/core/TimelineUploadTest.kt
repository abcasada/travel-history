package com.adamcasada.travel.core

import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.userAgent
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.NotTimelineException
import com.adamcasada.travel.core.queue.QueueRunner
import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.TooLargeException
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.core.text.NotificationTexts
import com.adamcasada.travel.core.text.ResultReporter
import com.adamcasada.travel.core.text.Sentences
import com.adamcasada.travel.core.text.UploadRow
import com.adamcasada.travel.core.upload.ChunkedUploader
import com.adamcasada.travel.core.upload.FailureReason
import com.adamcasada.travel.core.upload.Sleeper
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Timeline exports from the phone (D-430): picked, copied, queued, and sent through the import
 * uploads by the same uploader and queue as photos, with one result notification.
 */
class TimelineUploadTest {
    private val server = MockWebServer()
    private val fake = FakeUploadServer(chunkSize = 10).apply { scopes = listOf("photos", "trips_read", "imports") }
    private val queue = UploadQueue(MemoryQueueStore())
    private lateinit var dir: File
    private lateinit var manager: UploadManager
    private var now = 1_000_000L
    private var ids = 0
    private val finished = mutableListOf<QueuedUpload>()

    /** A SYNTHETIC Timeline export, as the phone's export writes it (an object). */
    private val export = """{"SYNTHETIC":"generated test data","semanticSegments":[]}""".toByteArray()

    @Before
    fun setUp() {
        server.dispatcher = fake
        server.start()
        dir = createTempDirectory("timeline-test").toFile()
        manager = UploadManager(queue, FileOutbox(File(dir, "outbox")), clock = { now }, newId = { "id-${++ids}" })
    }

    @After
    fun tearDown() {
        server.close()
        dir.deleteRecursively()
    }

    private fun api() = UploadApi(Pairing(server.url("/").toString().trimEnd('/'), TOKEN), UploadApi.client(userAgent("test")))

    private fun runner() =
        QueueRunner(
            queue,
            ChunkedUploader(api(), Sleeper { now += it }),
            sources = manager::source,
            clock = { now },
            onFinished = { finished += it; manager.onFinished(it) },
        )

    private fun pick(bytes: ByteArray = export, name: String = "Timeline.json", max: Long = 1_000) =
        manager.enqueueTimeline(name, bytes.inputStream(), max)

    @Test
    fun `the session says whether this pairing may upload Timeline exports`() {
        val session = api().session()
        assertTrue(session.canImportTimeline)
        assertEquals(2_147_483_648L, session.importLimits?.maxBytes)

        fake.scopes = listOf("photos", "trips_read")
        val without = api().session()
        assertFalse(without.canImportTimeline)
        assertNull(without.importLimits)
    }

    @Test
    fun `a picked export is copied, queued, sent and imported, under a fixed name`() {
        val item = pick(name = "my private name.json")
        assertTrue(item.isTimeline)
        assertEquals(0, item.tripId)
        assertEquals("my private name.json", item.displayName)

        val summary = runner().runOnce()

        assertEquals(QueueRunner.Summary(done = 1, failed = 0, unpaired = false, nextRunAt = null), summary)
        val done = queue.get(item.localId)!!
        assertEquals(State.DONE, done.state)
        assertEquals(900L, done.batchId)
        assertFalse(done.duplicate)
        val upload = fake.uploads.values.single()
        assertContentEquals(export, upload.data.toByteArray())
        assertEquals("google_timeline", upload.importKind)
        // The server records a name fixed by kind, never the picked file's.
        assertEquals("Timeline.json", upload.filename)
        assertTrue(fake.recorded.none { it.body?.utf8()?.contains("private") == true })
        assertEquals("POST uploads", fake.log.first())
        assertTrue(fake.log.any { it == "POST uploads/${upload.id}/complete" })
        assertTrue("GET imports/900" in fake.log)
        // Finished: the copy is gone.
        assertNull(manager.source(done))
        assertEquals("Imported into your location history. The Imports page in Travel shows what it added.", Sentences.status(done))
        assertEquals("Timeline export (my private name.json)", UploadRow.of(done).title)
    }

    @Test
    fun `an export the server already has is done, as a duplicate`() {
        fake.importResult = "duplicate"
        val item = pick()

        runner().runOnce()

        val done = queue.get(item.localId)!!
        assertEquals(State.DONE, done.state)
        assertTrue(done.duplicate)
        assertTrue(Sentences.status(done).startsWith("Already imported"))
        val result = ResultReporter.collect(queue).single()
        assertEquals("Timeline export already imported", NotificationTexts.result(result).title)
    }

    @Test
    fun `an import the server couldn't parse fails with its sentence and can be retried`() {
        fake.importResult = "failed"
        val item = pick()

        assertEquals(1, runner().runOnce().failed)

        val failed = queue.get(item.localId)!!
        assertEquals(State.FAILED, failed.state)
        assertEquals(FailureReason.PROCESSING_FAILED.name, failed.failure)
        assertTrue(Sentences.failure(failed).startsWith("The server couldn't import this file: ParseError: not a Timeline export."))
        assertTrue(UploadRow.of(failed).canRetry)
        // The copy stays for Retry.
        assertTrue(manager.source(failed) != null)
        val text = NotificationTexts.result(ResultReporter.collect(queue).single())
        assertEquals("The Timeline export couldn't be imported", text.title)
    }

    @Test
    fun `a pairing without the scope is refused with the server's sentence`() {
        val item = pick()
        fake.scopes = listOf("photos", "trips_read")

        runner().runOnce()

        val failed = queue.get(item.localId)!!
        assertEquals(FailureReason.REJECTED.name, failed.failure)
        assertTrue(Sentences.failure(failed).contains("no imports scope"))
        assertTrue(fake.uploads.isEmpty())
    }

    @Test
    fun `an interrupted upload resumes where the server stopped`() {
        val bytes = ("{" + " ".repeat(40) + "}").toByteArray()
        val item = pick(bytes)
        repeat(4) { fake.fault("PUT", "/chunks/2", 503) }

        val first = runner().runOnce()

        val waiting = queue.get(item.localId)!!
        assertEquals(State.WAITING, waiting.state)
        assertTrue(waiting.uploadId != null)
        assertEquals(20L, waiting.sentBytes)
        now = first.nextRunAt!!
        assertEquals(1, runner().runOnce().done)
        assertEquals(1, fake.uploads.size) // resumed, not started again
        assertContentEquals(bytes, fake.uploads.values.single().data.toByteArray())
    }

    @Test
    fun `photos and an export in one pass get one notification each`() {
        val photo = manager.stage("IMG_1.jpg", ByteArray(15) { 1 }.inputStream())
        manager.enqueue(12, listOf(photo), "Synthetic trip")
        pick()

        assertEquals(2, runner().runOnce().done)

        val results = ResultReporter.collect(queue)
        assertEquals(2, results.size)
        assertEquals(
            listOf("1 photo added to “Synthetic trip”", "Timeline export imported"),
            results.map { NotificationTexts.result(it).title },
        )
        assertTrue(ResultReporter.collect(queue).isEmpty()) // never twice
    }

    @Test
    fun `progress names the export`() {
        val item = pick()
        val sending = queue.update(item.localId) { it.copy(state = State.SENDING, sentBytes = 10) }!!
        val text = NotificationTexts.progress(listOf(sending))
        assertEquals("Sending a Timeline export", text.title)
        val processing = sending.copy(state = State.PROCESSING)
        assertEquals("Timeline.json, the server is importing it", NotificationTexts.progress(listOf(processing)).body)
        assertEquals("Sent. The server is importing it into your history.", Sentences.status(processing))
    }

    @Test
    fun `only a JSON file is queued, within the server's limit, and nothing stays otherwise`() {
        assertTrue(UploadManager.looksLikeJson("﻿ \n [ {".toByteArray()))
        assertTrue(UploadManager.looksLikeJson("\t{\"a\":1}".toByteArray()))
        assertFalse(UploadManager.looksLikeJson("%PDF-1.7".toByteArray()))
        assertFalse(UploadManager.looksLikeJson(ByteArray(0)))

        assertFailsWith<NotTimelineException> { pick("<gpx/>".toByteArray()) }
        assertFailsWith<TooLargeException> { pick(export, max = 10) }
        assertTrue(File(dir, "outbox").list().orEmpty().isEmpty())
        assertTrue(queue.all().isEmpty())

        assertEquals("Timeline.json", pick(name = " ").displayName)
    }

    @Test
    fun `a queue file written before Timeline uploads reads its items as photos`() {
        val store = MemoryQueueStore()
        store.text = """{"version":1,"items":[{"localId":"x","tripId":12,"file":"x","size":3,"displayName":"IMG.jpg"}]}"""
        val old = UploadQueue(store).all().single()
        assertEquals(QueuedUpload.Kind.PHOTO, old.kind)
        assertFalse(old.isTimeline)
        assertNull(old.batchId)
    }
}
