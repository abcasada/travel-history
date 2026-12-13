package com.adamcasada.travel.core

import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.RecordedRequest
import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.util.UUID

const val TOKEN = "upl_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"

/**
 * The companion API as docs/companion-upload.md describes it, in memory: per-token uploads,
 * chunk order and checksums, repeat of the last chunk, complete, processing, abort; the token's
 * session and the trip list (D-390); with the `imports` scope the import uploads and their
 * batches (D-430). Tests add
 * [faults] (answers given once, before the normal handling) to drive the retry paths.
 */
class FakeUploadServer(
    private val chunkSize: Int = 10,
    private val trips: Set<Long> = setOf(12L),
) : Dispatcher() {
    class Upload(val id: String, val tripId: Long, val total: Long) {
        var status = "open"
        val data = ByteArrayOutputStream()
        var nextIndex = 0
        var lastSha = ""
        var mediaId: Long? = null
        var error = ""
        var polls = 0

        /** An import upload (`/uploads`): its kind, the file name sent, and its batch once complete. */
        var importKind: String? = null
        var filename = ""
        var batchId: Long? = null
    }

    class Batch(val id: Long, val kind: String) {
        var status = "queued"
        var error = ""
        var polls = 0
    }

    val batches = LinkedHashMap<Long, Batch>()

    /** What an import's processing ends in: "done", "duplicate", "failed" or "unsupported". */
    var importResult = "done"
    private var nextBatchId = 900L

    class Fault(val method: String, val pathSuffix: String, val response: MockResponse)

    val uploads = LinkedHashMap<String, Upload>()

    /** "METHOD path" of every request, after /api/v1/. */
    val log = mutableListOf<String>()
    val recorded = mutableListOf<RecordedRequest>()
    val faults = mutableListOf<Fault>()

    var revoked = false
    var limitReached = false

    /** The token's scopes (`GET /companion/session`); without `trips_read` the list answers 403. */
    var scopes = listOf("photos", "trips_read")

    /** The trip list's rows as JSON objects (`GET /companion/trips`). */
    var tripList = listOf("""{"id":12,"title":"Synthetic trip","start_date":"2026-03-01","end_date":"2026-03-04"}""")

    /** GETs that still answer `processing` after complete. */
    var processingPolls = 1

    /** What processing ends in: null = done, else failed with this error. */
    var processingError: String? = null
    private var nextMediaId = 500L

    fun fault(method: String, pathSuffix: String, code: Int, detail: String = "x", headers: Map<String, String> = emptyMap()) {
        faults += Fault(method, pathSuffix, json(code, """{"detail":"$detail"}""", headers))
    }

    /** An upload already on the server, as if a previous run had sent [bytes] of [content]. */
    fun preload(content: ByteArray, sentChunks: Int, tripId: Long = 12L): Upload {
        val upload = Upload(UUID.randomUUID().toString(), tripId, content.size.toLong())
        val end = minOf(content.size, sentChunks * chunkSize)
        upload.data.write(content, 0, end)
        upload.nextIndex = sentChunks
        uploads[upload.id] = upload
        return upload
    }

    override fun dispatch(request: RecordedRequest): MockResponse {
        val method = request.method
        val path = request.url.encodedPath.removePrefix("/api/v1/")
        log += "$method $path"
        recorded += request
        if (revoked || request.headers["Authorization"] != "Bearer $TOKEN") {
            return json(401, """{"detail":"invalid token"}""")
        }
        faults.firstOrNull { it.method == method && path.endsWith(it.pathSuffix) }?.let {
            faults.remove(it)
            return it.response
        }
        val parts = path.split('/')
        return when {
            method == "GET" && path == "companion/session" -> json(
                200,
                """{"token_prefix":"upl_AAAA","name":"Synthetic phone","scopes":[${scopes.joinToString(",") { "\"$it\"" }}],""" +
                    """"photo_limits":{"max_bytes":41943040,"chunk_bytes":$chunkSize,"max_pixels":64000000,"formats":["jpeg","png","webp","heif"]},""" +
                    """"import_limits":${if ("imports" in scopes) importLimits else "null"}}""",
            )
            (parts[0] == "uploads" || parts[0] == "imports") && "imports" !in scopes ->
                json(403, """{"detail":"this device's pairing can't do that (no imports scope)"}""")
            method == "POST" && path == "uploads" -> startImport(request)
            method == "GET" && parts.size == 2 && parts[0] == "uploads" -> withImport(parts[1]) { importState(200, it) }
            method == "PUT" && parts.size == 4 && parts[0] == "uploads" && parts[2] == "chunks" ->
                withImport(parts[1]) { chunk(it, parts[3].toInt(), request) }
            method == "POST" && parts.size == 3 && parts[0] == "uploads" && parts[2] == "complete" -> withImport(parts[1]) { completeImport(it) }
            method == "DELETE" && parts.size == 2 && parts[0] == "uploads" -> withImport(parts[1]) {
                if (it.status == "open") it.status = "aborted"
                MockResponse.Builder().code(204).build()
            }
            method == "GET" && parts.size == 2 && parts[0] == "imports" -> {
                val batch = parts[1].toLongOrNull()?.let { batches[it] } ?: return json(404, """{"detail":"Not Found"}""")
                batchState(200, progress(batch))
            }
            method == "GET" && path == "companion/trips" ->
                if ("trips_read" in scopes) {
                    json(200, tripList.joinToString(",", "[", "]"))
                } else {
                    json(403, """{"detail":"this device's pairing can't read the trip list; pair it again"}""")
                }
            method == "POST" && parts.size == 4 && parts[0] == "trips" && parts[3] == "uploads" -> start(parts[1].toLong(), request)
            method == "GET" && parts.size == 3 && parts[1] == "uploads" -> withUpload(parts[2]) { get(it) }
            method == "PUT" && parts.size == 5 && parts[3] == "chunks" -> withUpload(parts[2]) { chunk(it, parts[4].toInt(), request) }
            method == "POST" && parts.size == 4 && parts[3] == "complete" -> withUpload(parts[2]) { complete(it) }
            method == "DELETE" && parts.size == 3 -> withUpload(parts[2]) {
                if (it.status == "open") it.status = "aborted"
                MockResponse.Builder().code(204).build()
            }
            else -> json(404, """{"detail":"Not Found"}""")
        }
    }

    private fun start(tripId: Long, request: RecordedRequest): MockResponse {
        if (tripId !in trips) return json(404, """{"detail":"trip not found"}""")
        if (limitReached) return json(409, """{"detail":"this trip's photo limit is reached"}""")
        val body = request.body?.utf8() ?: ""
        val size = Regex("""^\{"size":(\d+)}$""").find(body)?.groupValues?.get(1)?.toLong()
            ?: return json(422, """{"detail":"bad body"}""")
        if (size == 0L) return json(422, """{"detail":"the file is empty"}""")
        val upload = Upload(UUID.randomUUID().toString(), tripId, size)
        uploads[upload.id] = upload
        return state(201, upload)
    }

    /** Import limits as the session reports them with the `imports` scope. */
    var importLimits = """{"max_bytes":2147483648,"chunk_bytes":$chunkSize,"kinds":["google_timeline","gpx"]}"""

    private fun startImport(request: RecordedRequest): MockResponse {
        val body = request.body?.utf8() ?: ""
        val size = Regex(""""size":(\d+)""").find(body)?.groupValues?.get(1)?.toLong()
            ?: return json(422, """{"detail":"bad body"}""")
        val kind = Regex(""""kind":"([a-z_]+)"""").find(body)?.groupValues?.get(1) ?: return json(422, """{"detail":"bad body"}""")
        if (kind !in setOf("google_timeline", "gpx")) return json(422, """{"detail":"the companion uploads only Timeline and GPX files"}""")
        if (size == 0L) return json(422, """{"detail":"empty file"}""")
        val upload = Upload(UUID.randomUUID().toString(), 0, size)
        upload.importKind = kind
        upload.filename = Regex(""""filename":"([^"]*)"""").find(body)?.groupValues?.get(1).orEmpty()
        uploads[upload.id] = upload
        return importState(201, upload)
    }

    private fun completeImport(upload: Upload): MockResponse {
        if (upload.status != "open") return json(409, """{"detail":"upload is not open"}""")
        if (upload.data.size().toLong() != upload.total) return json(409, """{"detail":"upload is incomplete"}""")
        upload.status = "complete"
        val batch = Batch(nextBatchId++, upload.importKind!!)
        batches[batch.id] = batch
        upload.batchId = batch.id
        return batchState(202, batch)
    }

    private fun progress(batch: Batch): Batch {
        if (batch.status == "queued" && ++batch.polls > processingPolls) {
            batch.status = importResult
            if (importResult == "failed") batch.error = "ParseError: not a Timeline export"
        }
        return batch
    }

    private fun withImport(id: String, handle: (Upload) -> MockResponse): MockResponse {
        val upload = uploads[id]?.takeIf { it.importKind != null } ?: return json(404, """{"detail":"Not Found"}""")
        return handle(upload)
    }

    private fun importState(code: Int, u: Upload): MockResponse =
        json(
            code,
            """{"id":"${u.id}","filename":"${u.filename}","kind":"${u.importKind}","total_size":${u.total},""" +
                """"chunk_size":$chunkSize,"received_bytes":${u.data.size()},"next_index":${u.nextIndex},""" +
                """"status":"${u.status}","import_batch_id":${u.batchId ?: "null"}}""",
        )

    private fun batchState(code: Int, b: Batch): MockResponse =
        json(
            code,
            """{"id":${b.id},"kind":"${b.kind}","status":"${b.status}","original_name":null,"size_bytes":null,""" +
                """"summary":{},"error":"${b.error}","created_at":"2026-01-01T00:00:00Z","finished_at":null}""",
        )

    private fun get(upload: Upload): MockResponse {
        if (upload.status == "processing" && ++upload.polls > processingPolls) {
            val error = processingError
            if (error == null) {
                upload.status = "done"
                upload.mediaId = nextMediaId++
            } else {
                upload.status = "failed"
                upload.error = error
            }
        }
        return state(200, upload)
    }

    /** A chunk's answer: the photo upload's or the import upload's record. */
    private fun answer(upload: Upload) = if (upload.importKind != null) importState(200, upload) else state(200, upload)

    private fun chunk(upload: Upload, index: Int, request: RecordedRequest): MockResponse {
        val bytes = request.body?.toByteArray() ?: ByteArray(0)
        val sha = request.headers["X-Chunk-SHA256"] ?: return json(422, """{"detail":"missing X-Chunk-SHA256"}""")
        if (upload.status != "open") return json(409, """{"detail":"upload is not open"}""")
        if (index == upload.nextIndex - 1 && sha == upload.lastSha) return answer(upload)
        if (index != upload.nextIndex) return json(409, """{"detail":"expected chunk ${upload.nextIndex}"}""")
        if (sha != sha256(bytes)) return json(422, """{"detail":"checksum mismatch"}""")
        val remaining = upload.total - upload.data.size()
        if (bytes.size > remaining) return json(413, """{"detail":"more data than declared"}""")
        if (bytes.size < chunkSize && bytes.size.toLong() != remaining) return json(422, """{"detail":"short chunk"}""")
        upload.data.write(bytes)
        upload.nextIndex++
        upload.lastSha = sha
        return answer(upload)
    }

    private fun complete(upload: Upload): MockResponse {
        if (upload.status != "open") return json(409, """{"detail":"upload is not open"}""")
        if (upload.data.size().toLong() != upload.total) return json(409, """{"detail":"upload is incomplete"}""")
        upload.status = "processing"
        return state(202, upload)
    }

    private fun withUpload(id: String, handle: (Upload) -> MockResponse): MockResponse {
        val upload = uploads[id] ?: return json(404, """{"detail":"upload not found"}""")
        return handle(upload)
    }

    private fun state(code: Int, u: Upload): MockResponse {
        val media = u.mediaId?.toString() ?: "null"
        return json(
            code,
            """{"id":"${u.id}","trip_id":${u.tripId},"total_size":${u.total},"chunk_size":$chunkSize,""" +
                """"received_bytes":${u.data.size()},"next_index":${u.nextIndex},"status":"${u.status}",""" +
                """"error":"${u.error}","media_id":$media,"created_at":"2026-01-01T00:00:00Z","extra":1}""",
        )
    }

    private fun json(code: Int, body: String, headers: Map<String, String> = emptyMap()): MockResponse {
        val builder = MockResponse.Builder().code(code).addHeader("Content-Type", "application/json").body(body)
        headers.forEach { (k, v) -> builder.addHeader(k, v) }
        return builder.build()
    }

    companion object {
        fun sha256(bytes: ByteArray): String =
            MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
    }
}
