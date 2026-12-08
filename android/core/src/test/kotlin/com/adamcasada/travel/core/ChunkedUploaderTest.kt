package com.adamcasada.travel.core

import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.userAgent
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.upload.ByteArrayChunkSource
import com.adamcasada.travel.core.upload.ChunkedUploader
import com.adamcasada.travel.core.upload.FailureReason
import com.adamcasada.travel.core.upload.RetryPolicy
import com.adamcasada.travel.core.upload.Sleeper
import com.adamcasada.travel.core.upload.UploadOutcome
import mockwebserver3.MockWebServer
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.IOException
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ChunkedUploaderTest {
    private val server = MockWebServer()
    private val fake = FakeUploadServer(chunkSize = 10)
    private val sleeps = mutableListOf<Long>()
    private val sleeper = Sleeper { sleeps += it }

    /** Requests (counted from 1) that fail with an IOException before reaching the server. */
    private val dropRequests = mutableSetOf<Int>()
    private var requestCount = 0

    private val content = ByteArray(35) { (it * 7).toByte() }
    private val events = mutableListOf<String>()
    private var cancelAfterChunks = Int.MAX_VALUE

    private val listener = object : ChunkedUploader.Listener {
        var chunks = 0

        override fun onStarted(uploadId: String) {
            events += "started"
        }

        override fun onProgress(sentBytes: Long, totalBytes: Long) {
            chunks++
            events += "progress $sentBytes/$totalBytes"
        }

        override fun onCompleted(uploadId: String) {
            events += "completed"
        }

        override fun onRestart() {
            events += "restart"
        }

        override fun isCancelled() = chunks >= cancelAfterChunks
    }

    @Before
    fun setUp() {
        server.dispatcher = fake
        server.start()
    }

    @After
    fun tearDown() = server.close()

    private fun uploader(policy: RetryPolicy = RetryPolicy()): ChunkedUploader {
        val base = UploadApi.client(userAgent("test"))
        val client: OkHttpClient = base.newBuilder()
            .addInterceptor(
                Interceptor { chain ->
                    if (++requestCount in dropRequests) throw IOException("connection reset")
                    chain.proceed(chain.request())
                },
            ).build()
        val pairing = Pairing(server.url("/").toString().trimEnd('/'), TOKEN)
        return ChunkedUploader(UploadApi(pairing, client), sleeper, policy)
    }

    private fun upload(resumeId: String? = null, completed: Boolean = false, policy: RetryPolicy = RetryPolicy()) =
        uploader(policy).upload(12L, ByteArrayChunkSource(content), resumeId, completed, listener)

    private fun onlyUpload() = fake.uploads.values.single()

    @Test
    fun `sends every chunk in order, completes and reports the photo`() {
        val outcome = upload()

        assertEquals(UploadOutcome.Done(500L), outcome)
        assertContentEquals(content, onlyUpload().data.toByteArray())
        assertEquals(
            listOf("started", "progress 10/35", "progress 20/35", "progress 30/35", "progress 35/35", "completed"),
            events,
        )
        val path = "photos/uploads/${onlyUpload().id}"
        assertEquals(
            listOf(
                "POST trips/12/photos/uploads",
                "PUT $path/chunks/0",
                "PUT $path/chunks/1",
                "PUT $path/chunks/2",
                "PUT $path/chunks/3",
                "POST $path/complete",
                "GET $path",
                "GET $path",
            ),
            fake.log,
        )
    }

    @Test
    fun `sends nothing about the device or the file beyond size, bytes and checksums`() {
        upload()

        val start = fake.recorded.first()
        assertEquals("""{"size":35}""", start.body?.utf8())
        val allowed = setOf(
            "authorization", "accept", "user-agent", "content-type", "content-length", "x-chunk-sha256",
            "host", "connection", "accept-encoding",
        )
        for (request in fake.recorded) {
            val names = request.headers.names().map { it.lowercase() }.toSet()
            assertTrue(allowed.containsAll(names), "unexpected headers ${names - allowed}")
            assertEquals("TravelCompanion/test", request.headers["User-Agent"])
        }
    }

    @Test
    fun `resumes a started upload at the server's next index`() {
        val existing = fake.preload(content, sentChunks = 2)

        val outcome = upload(resumeId = existing.id)

        assertTrue(outcome is UploadOutcome.Done)
        assertContentEquals(content, existing.data.toByteArray())
        val chunkPuts = fake.log.filter { it.startsWith("PUT") }.map { it.substringAfterLast('/') }
        assertEquals(listOf("2", "3"), chunkPuts)
        assertTrue("started" !in events)
    }

    @Test
    fun `a wrong-index conflict asks where the upload stands and carries on`() {
        fake.fault("PUT", "/chunks/1", 409, "expected chunk 2")

        val outcome = upload()

        assertTrue(outcome is UploadOutcome.Done)
        assertContentEquals(content, onlyUpload().data.toByteArray())
        val afterConflict = fake.log.indexOfFirst { it.endsWith("/chunks/1") } + 1
        assertTrue(fake.log[afterConflict].startsWith("GET photos/uploads/"))
    }

    @Test
    fun `complete before every byte resumes the chunks`() {
        fake.fault("POST", "/complete", 409, "upload is incomplete")

        assertTrue(upload() is UploadOutcome.Done)
    }

    @Test
    fun `server errors and dropped connections are retried with growing waits`() {
        fake.fault("PUT", "/chunks/0", 503)
        dropRequests += 4 // the retry of chunk 0 is request 4 (start, chunk 0, GET, chunk 0)

        val outcome = upload()

        assertTrue(outcome is UploadOutcome.Done)
        assertContentEquals(content, onlyUpload().data.toByteArray())
        assertEquals(listOf(1_000L, 2_000L), sleeps.take(2))
    }

    @Test
    fun `an outage that lasts goes back to the scheduler and keeps the upload`() {
        repeat(10) { fake.fault("PUT", "/chunks/0", 502) }

        val outcome = upload()

        assertEquals(UploadOutcome.RetryLater(60, "server error 502"), outcome)
        assertEquals(listOf(1_000L, 2_000L, 4_000L), sleeps)
        assertEquals("open", onlyUpload().status)
        assertEquals(listOf("started"), events)
    }

    @Test
    fun `a short rate limit is waited out, a long one goes back to the scheduler`() {
        fake.fault("PUT", "/chunks/1", 429, headers = mapOf("Retry-After" to "5"))
        assertTrue(upload() is UploadOutcome.Done)
        assertTrue(5_000L in sleeps)

        fake.fault("POST", "/uploads", 429, headers = mapOf("Retry-After" to "600"))
        assertEquals(UploadOutcome.RetryLater(600, "rate limited"), upload())
    }

    @Test
    fun `a lost partial file starts a new upload`() {
        val existing = fake.preload(content, sentChunks = 1)
        fake.fault("GET", existing.id, 410, "this upload is gone")

        val outcome = upload(resumeId = existing.id)

        assertTrue(outcome is UploadOutcome.Done)
        assertEquals(listOf("restart", "started"), events.take(2))
        assertEquals(2, fake.uploads.size)
    }

    @Test
    fun `a stalled upload the server failed starts over, but not forever`() {
        val existing = fake.preload(content, sentChunks = 1).apply {
            status = "failed"
            error = "the upload stalled"
        }
        assertTrue(upload(resumeId = existing.id) is UploadOutcome.Done)

        repeat(5) { fake.fault("PUT", "/chunks/0", 410, "this upload is gone") }
        val outcome = upload()
        assertEquals(FailureReason.TOO_MANY_RESTARTS, (outcome as UploadOutcome.Failed).reason)
    }

    @Test
    fun `a refused token stops with Unpaired`() {
        fake.revoked = true

        assertEquals(UploadOutcome.Unpaired, upload())
    }

    @Test
    fun `a trip that can't take photos, or its limit, fails at once`() {
        fake.limitReached = true
        assertEquals(FailureReason.LIMIT_REACHED, (upload() as UploadOutcome.Failed).reason)

        val other = uploader().upload(99L, ByteArrayChunkSource(content), null, false, listener)
        assertEquals(FailureReason.TRIP_UNAVAILABLE, (other as UploadOutcome.Failed).reason)
    }

    @Test
    fun `an empty file is refused`() {
        val outcome = uploader().upload(12L, ByteArrayChunkSource(ByteArray(0)), null, false, listener)

        assertEquals(UploadOutcome.Failed(FailureReason.REJECTED, "422: the file is empty"), outcome)
    }

    @Test
    fun `the server's processing error is reported`() {
        fake.processingError = "this photo couldn't be processed"

        assertEquals(UploadOutcome.Failed(FailureReason.PROCESSING_FAILED, "this photo couldn't be processed"), upload())
    }

    @Test
    fun `slow processing hands back, and a later run only polls`() {
        fake.processingPolls = 1_000
        val policy = RetryPolicy(pollFirstMillis = 1_000, pollMaxMillis = 1_000, pollTotalMillis = 3_000)

        assertEquals(UploadOutcome.StillProcessing, upload(policy = policy))
        val id = onlyUpload().id
        fake.processingPolls = 0
        fake.log.clear()

        assertEquals(UploadOutcome.Done(500L), upload(resumeId = id, completed = true))
        assertTrue(fake.log.all { it == "GET photos/uploads/$id" })
    }

    @Test
    fun `a resumed upload of a different size is aborted and started again`() {
        val other = fake.preload(ByteArray(50), sentChunks = 1)

        assertTrue(upload(resumeId = other.id) is UploadOutcome.Done)
        assertEquals("aborted", other.status)
        assertEquals(2, fake.uploads.size)
    }

    @Test
    fun `a checksum mismatch resends the chunk`() {
        fake.fault("PUT", "/chunks/2", 422, "checksum mismatch")

        assertTrue(upload() is UploadOutcome.Done)
        assertContentEquals(content, onlyUpload().data.toByteArray())
    }

    @Test
    fun `cancelling between chunks keeps the upload to resume`() {
        cancelAfterChunks = 2

        assertEquals(UploadOutcome.Cancelled, upload())
        assertEquals(2, onlyUpload().nextIndex)

        cancelAfterChunks = Int.MAX_VALUE
        listener.chunks = 0
        assertTrue(upload(resumeId = onlyUpload().id) is UploadOutcome.Done)
        assertContentEquals(content, onlyUpload().data.toByteArray())
    }
}
