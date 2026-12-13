package com.adamcasada.travel.core.upload

import com.adamcasada.travel.core.api.ApiException
import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.UploadState
import java.io.IOException

/**
 * Sends one file through the resumable chunked upload API (docs/companion-upload.md "The flow"
 * and "Retries"): a photo to a trip, or a Timeline export to the account's history
 * ([UploadTarget], D-430). Resumes where the server says it stopped. Blocking: the Android job
 * runs it on a background thread.
 *
 * The server's record is the truth: after anything unexpected the uploader asks for the upload
 * (`GET`) and continues at its `next_index`. Chunks and complete are safe to repeat. It never
 * starts a second upload for the same file while the first may still be alive, except after
 * 410 or an upload the server failed before completion ("the upload stalled"), and then at
 * most [RetryPolicy.maxRestarts] times.
 */
class ChunkedUploader(
    private val api: UploadApi,
    private val sleeper: Sleeper = Sleeper.REAL,
    private val policy: RetryPolicy = RetryPolicy(),
) {
    /** What the caller persists, so a later run (or a restarted process) resumes rather than repeats. */
    interface Listener {
        /** A server upload exists: store [uploadId] before any chunk is sent. */
        fun onStarted(uploadId: String) {}

        fun onProgress(sentBytes: Long, totalBytes: Long) {}

        /** Complete was accepted: a later run only has to ask for the result. */
        fun onCompleted(uploadId: String) {}

        /** The old upload is abandoned; forget its id (a new one follows). */
        fun onRestart() {}

        fun isCancelled(): Boolean = false
    }

    /**
     * Uploads [source] as a photo to [tripId], resuming [resumeId] if given ([completed]: its
     * complete was already accepted).
     */
    fun upload(
        tripId: Long,
        source: ChunkSource,
        resumeId: String?,
        completed: Boolean,
        listener: Listener,
    ): UploadOutcome = upload(photoTarget(tripId), source, resumeId, completed, listener)

    /** Uploads [source] to [target], as above. */
    fun upload(
        target: UploadTarget,
        source: ChunkSource,
        resumeId: String?,
        completed: Boolean,
        listener: Listener,
    ): UploadOutcome = Run(target, source, resumeId, completed, listener).go()

    fun photoTarget(tripId: Long): UploadTarget = PhotoTarget(api, tripId)

    fun importTarget(kind: String): UploadTarget = ImportTarget(api, kind)

    private enum class Phase { START, GET, CHUNK, COMPLETE, POLL }

    private inner class Run(
        val target: UploadTarget,
        val source: ChunkSource,
        var uploadId: String?,
        var completed: Boolean,
        val listener: Listener,
    ) {
        var phase = Phase.START
        var failures = 0
        var conflicts = 0
        var restarts = 0
        var steps = 0

        fun go(): UploadOutcome {
            while (true) {
                if (listener.isCancelled()) return UploadOutcome.Cancelled
                if (++steps > MAX_STEPS) return UploadOutcome.RetryLater(policy.laterSeconds, "no progress")
                val outcome = try {
                    step()
                } catch (e: ApiException) {
                    handle(e)
                } catch (e: IOException) {
                    // Reading the local copy failed (the outbox file went away or changed).
                    return UploadOutcome.Failed(FailureReason.FILE_MISSING, e.message ?: "unreadable")
                }
                if (outcome != null) return outcome
            }
        }

        /** One pass: an upload to work on, the missing chunks, complete, the result. Null = go round again. */
        private fun step(): UploadOutcome? {
            val id = uploadId
            val state = if (id == null) {
                phase = Phase.START
                target.start(source.size).also {
                    uploadId = it.id
                    listener.onStarted(it.id)
                }
            } else {
                phase = Phase.GET
                target.get(id)
            }
            return when (state.status) {
                UploadState.OPEN -> {
                    completed = false
                    if (state.totalSize != source.size) {
                        abortQuietly(state.id)
                        return restart()
                    }
                    val sent = sendRemaining(state) ?: return UploadOutcome.Cancelled
                    phase = Phase.COMPLETE
                    val processing = target.complete(sent.id)
                    markCompleted(sent.id)
                    poll(processing)
                }
                UploadState.PROCESSING -> {
                    markCompleted(state.id)
                    poll(state)
                }
                else -> finished(state)
            }
        }

        private fun sendRemaining(start: UploadState): UploadState? {
            var state = start
            val chunk = state.chunkSize
            if (chunk <= 0) throw ApiException.BadResponse("chunk_size ${state.chunkSize}")
            val total = state.totalSize
            val count = ((total + chunk - 1) / chunk).toInt()
            var index = state.nextIndex
            while (index < count) {
                if (listener.isCancelled()) return null
                val offset = index * chunk
                val length = minOf(chunk, total - offset)
                val sha = source.sha256(offset, length)
                phase = Phase.CHUNK
                state = target.putChunk(state.id, index, ChunkBody(source, offset, length), sha)
                if (state.nextIndex <= index) throw ApiException.BadResponse("chunk $index wasn't counted")
                failures = 0
                conflicts = 0
                listener.onProgress(state.receivedBytes, total)
                index = state.nextIndex
            }
            return state
        }

        private fun poll(start: UploadState): UploadOutcome? {
            var state = start
            var waited = 0L
            var delay = policy.pollFirstMillis
            while (state.status == UploadState.PROCESSING) {
                if (listener.isCancelled()) return UploadOutcome.Cancelled
                if (waited >= policy.pollTotalMillis) return UploadOutcome.StillProcessing
                sleeper.sleep(delay)
                waited += delay
                delay = minOf(delay * 2, policy.pollMaxMillis)
                phase = Phase.POLL
                state = target.get(state.id)
            }
            return finished(state)
        }

        private fun finished(state: UploadState): UploadOutcome? =
            when (state.status) {
                UploadState.DONE -> UploadOutcome.Done(state.mediaId)
                UploadState.DUPLICATE -> UploadOutcome.Done(state.mediaId, duplicate = true)
                UploadState.FAILED, UploadState.ABORTED ->
                    if (completed) {
                        UploadOutcome.Failed(FailureReason.PROCESSING_FAILED, state.error.ifEmpty { state.status })
                    } else {
                        // Failed before completion: stalled for a day, or aborted. Start over.
                        restart()
                    }
                // Open again after complete: the next pass sends what's missing.
                UploadState.OPEN -> null
                else -> throw ApiException.BadResponse("unknown status ${state.status}")
            }

        private fun handle(e: ApiException): UploadOutcome? =
            when (e) {
                is ApiException.Unauthorized -> UploadOutcome.Unpaired
                is ApiException.RateLimited ->
                    if (e.retryAfterSeconds <= policy.maxInRunWaitSeconds && ++failures < policy.maxAttempts * 2) {
                        sleeper.sleep(e.retryAfterSeconds * 1000)
                        null
                    } else {
                        UploadOutcome.RetryLater(e.retryAfterSeconds, "rate limited")
                    }
                is ApiException.Network, is ApiException.ServerError, is ApiException.BadResponse -> transient(e)
                is ApiException.Conflict ->
                    when {
                        phase == Phase.START -> UploadOutcome.Failed(FailureReason.LIMIT_REACHED, e.message ?: "")
                        // Wrong index, or complete before every byte: ask where it stands, go on.
                        ++conflicts <= MAX_CONFLICTS -> null
                        else -> UploadOutcome.RetryLater(policy.laterSeconds, "conflicts")
                    }
                is ApiException.Gone -> restart()
                is ApiException.NotFound ->
                    when {
                        phase == Phase.START -> UploadOutcome.Failed(FailureReason.TRIP_UNAVAILABLE, e.message ?: "")
                        // The server keeps a finished upload two days; after that the result is unknown.
                        completed -> UploadOutcome.Failed(FailureReason.PROCESSING_FAILED, "the result is no longer known")
                        else -> restart()
                    }
                is ApiException.Rejected ->
                    if (phase == Phase.CHUNK && e.status == 422 && failures + 1 < policy.maxAttempts) {
                        // A checksum mismatch: the bytes changed on the way. Send the chunk again.
                        transient(e)
                    } else {
                        UploadOutcome.Failed(FailureReason.REJECTED, e.message ?: "")
                    }
            }

        private fun transient(e: ApiException): UploadOutcome? {
            failures++
            if (failures >= policy.maxAttempts) return UploadOutcome.RetryLater(policy.laterSeconds, e.message ?: "")
            sleeper.sleep(policy.baseDelayMillis shl (failures - 1))
            return null
        }

        private fun restart(): UploadOutcome? {
            if (++restarts > policy.maxRestarts) {
                return UploadOutcome.Failed(FailureReason.TOO_MANY_RESTARTS, "the server kept losing the upload")
            }
            uploadId = null
            completed = false
            listener.onRestart()
            return null
        }

        private fun markCompleted(id: String) {
            if (!completed) {
                completed = true
                listener.onCompleted(id)
            }
        }

        private fun abortQuietly(id: String) {
            try {
                target.abort(id)
            } catch (_: ApiException) {
                // It expires on its own after a day.
            }
        }
    }

    private companion object {
        const val MAX_CONFLICTS = 5
        const val MAX_STEPS = 200
    }
}
