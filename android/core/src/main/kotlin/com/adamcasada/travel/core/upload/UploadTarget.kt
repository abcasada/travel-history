package com.adamcasada.travel.core.upload

import com.adamcasada.travel.core.api.ImportBatchState
import com.adamcasada.travel.core.api.ImportUploadState
import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.UploadState
import okhttp3.RequestBody

/**
 * Where [ChunkedUploader] sends a file: the photo uploads of one trip, or the import uploads
 * (D-430). Both speak the same chunk protocol (D-33); every answer is put in the photo upload's
 * terms ([UploadState]), so the uploader's resume, retry and restart rules are the same for both.
 */
interface UploadTarget {
    fun start(size: Long): UploadState

    fun get(uploadId: String): UploadState

    fun putChunk(uploadId: String, index: Int, body: RequestBody, sha256Hex: String): UploadState

    fun complete(uploadId: String): UploadState

    fun abort(uploadId: String)
}

/** A photo to [tripId] (`/trips/{id}/photos/uploads`, `/photos/uploads/{id}`). */
class PhotoTarget(private val api: UploadApi, private val tripId: Long) : UploadTarget {
    override fun start(size: Long) = api.start(tripId, size)

    override fun get(uploadId: String) = api.get(uploadId)

    override fun putChunk(uploadId: String, index: Int, body: RequestBody, sha256Hex: String) =
        api.putChunk(uploadId, index, body, sha256Hex)

    override fun complete(uploadId: String) = api.complete(uploadId)

    override fun abort(uploadId: String) = api.abort(uploadId)
}

/**
 * A location history file of [kind] (`/uploads`, then the batch at `/imports/{id}`).
 *
 * In the photo terms: the upload is `open` while chunks go in; once complete, its batch's status
 * stands for it (queued or processing → `processing`; done; duplicate, the server already had these
 * bytes; failed or unsupported → `failed` with the server's sentence). The batch id takes the
 * photo's place in `media_id`.
 */
class ImportTarget(private val api: UploadApi, private val kind: String) : UploadTarget {
    override fun start(size: Long) = api.startImport(kind, fileNameFor(kind), size).toState(null)

    override fun get(uploadId: String): UploadState {
        val upload = api.getImport(uploadId)
        val batchId = upload.importBatchId
        val batch = if (upload.status == COMPLETE && batchId != null) api.importBatch(batchId) else null
        return upload.toState(batch)
    }

    override fun putChunk(uploadId: String, index: Int, body: RequestBody, sha256Hex: String) =
        api.putImportChunk(uploadId, index, body, sha256Hex).toState(null)

    override fun complete(uploadId: String): UploadState {
        val batch = api.completeImport(uploadId)
        return UploadState(
            id = uploadId,
            tripId = 0,
            totalSize = 0,
            chunkSize = 0,
            receivedBytes = 0,
            nextIndex = 0,
            status = statusOf(batch),
            error = errorOf(batch),
            mediaId = batch.id,
        )
    }

    override fun abort(uploadId: String) = api.abortImport(uploadId)

    private fun ImportUploadState.toState(batch: ImportBatchState?) =
        UploadState(
            id = id,
            tripId = 0,
            totalSize = totalSize,
            chunkSize = chunkSize,
            receivedBytes = receivedBytes,
            nextIndex = nextIndex,
            status = when {
                status == OPEN -> UploadState.OPEN
                status == ABORTED -> UploadState.ABORTED
                batch != null -> statusOf(batch)
                // Complete but no batch named: the server still has to make it.
                else -> UploadState.PROCESSING
            },
            error = batch?.let { errorOf(it) }.orEmpty(),
            mediaId = batch?.id ?: importBatchId,
        )

    private fun statusOf(batch: ImportBatchState): String = when (batch.status) {
        "queued", "processing" -> UploadState.PROCESSING
        "done" -> UploadState.DONE
        "duplicate" -> UploadState.DUPLICATE
        else -> UploadState.FAILED
    }

    private fun errorOf(batch: ImportBatchState): String =
        batch.error.ifEmpty { if (batch.status == "unsupported") "the server can't import this kind of file yet" else "" }

    companion object {
        const val GOOGLE_TIMELINE = "google_timeline"
        private const val OPEN = "open"
        private const val ABORTED = "aborted"
        private const val COMPLETE = "complete"

        /**
         * The name the server records for the archived file: fixed by kind, so nothing the
         * person named a file on the phone leaves it.
         */
        fun fileNameFor(kind: String) = when (kind) {
            GOOGLE_TIMELINE -> "Timeline.json"
            "gpx" -> "track.gpx"
            else -> "upload"
        }
    }
}
