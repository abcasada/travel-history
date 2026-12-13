package com.adamcasada.travel.core.queue

import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.upload.ChunkSource
import com.adamcasada.travel.core.upload.ChunkedUploader
import com.adamcasada.travel.core.upload.FailureReason
import com.adamcasada.travel.core.upload.ImportTarget
import com.adamcasada.travel.core.upload.UploadOutcome

/**
 * One pass over the queue, as the Android job runs it (a user-initiated data transfer job on
 * Android 14+, WorkManager before; D-310): every runnable item in order, one at a time.
 *
 * - A passing problem (network, server, rate limit) ends the pass: the rest would hit it too.
 *   The job asks the scheduler to run again at [Summary.nextRunAt].
 * - A refused token pauses everything as [State.NEEDS_PAIRING] until the device pairs again.
 * - Finished items (done or failed) go to [onFinished]: the app deletes the outbox copy and
 *   posts the result notification.
 */
class QueueRunner(
    private val queue: UploadQueue,
    private val uploader: ChunkedUploader,
    /** The item's local copy, or null when it's gone. */
    private val sources: (QueuedUpload) -> ChunkSource?,
    private val clock: () -> Long,
    private val cancelled: () -> Boolean = { false },
    private val onFinished: (QueuedUpload) -> Unit = {},
    private val onProgress: (QueuedUpload) -> Unit = {},
) {
    data class Summary(
        val done: Int,
        val failed: Int,
        val unpaired: Boolean,
        /** When the scheduler should run the queue again (epoch ms), or null when nothing waits. */
        val nextRunAt: Long?,
    )

    fun runOnce(): Summary {
        var done = 0
        var failed = 0
        var unpaired = false
        var retryAt: Long? = null
        loop@ for (start in queue.runnable(clock())) {
            if (cancelled()) break
            val source = sources(start)
            if (source == null) {
                finish(start.localId) { it.failed(FailureReason.FILE_MISSING, "the shared file is no longer on the phone") }
                failed++
                continue
            }
            if (start.state != State.PROCESSING) queue.update(start.localId) { it.copy(state = State.SENDING) }
            val target = if (start.isTimeline) {
                uploader.importTarget(ImportTarget.GOOGLE_TIMELINE)
            } else {
                uploader.photoTarget(start.tripId)
            }
            val outcome = uploader.upload(target, source, start.uploadId, start.completed, listenerFor(start.localId))
            val now = clock()
            when (outcome) {
                is UploadOutcome.Done -> {
                    finish(start.localId) {
                        val result = it.copy(state = State.DONE, failure = "", detail = "")
                        if (it.isTimeline) {
                            result.copy(batchId = outcome.mediaId, duplicate = outcome.duplicate)
                        } else {
                            result.copy(mediaId = outcome.mediaId)
                        }
                    }
                    done++
                }
                is UploadOutcome.Failed -> {
                    finish(start.localId) { it.failed(outcome.reason, outcome.detail) }
                    failed++
                }
                is UploadOutcome.RetryLater -> {
                    val at = now + outcome.afterSeconds * 1000
                    retryAt = at
                    queue.update(start.localId) {
                        it.copy(
                            state = if (it.completed) State.PROCESSING else State.WAITING,
                            attempts = it.attempts + 1,
                            notBefore = at,
                            detail = outcome.detail,
                        )
                    }
                    break@loop
                }
                UploadOutcome.StillProcessing ->
                    queue.update(start.localId) { it.copy(state = State.PROCESSING, notBefore = now + PROCESSING_RECHECK_MS) }
                UploadOutcome.Unpaired -> {
                    queue.updateAll { if (it.state.finished) it else it.copy(state = State.NEEDS_PAIRING) }
                    unpaired = true
                    break@loop
                }
                // Left as it is: SENDING or PROCESSING resumes on the next run.
                UploadOutcome.Cancelled -> break@loop
            }
        }
        // After an outage nothing runs before the retry time, though later items are "due".
        val next = if (unpaired) null else queue.nextWake(clock())?.let { maxOf(it, retryAt ?: 0) }
        return Summary(done, failed, unpaired, next)
    }

    private fun listenerFor(localId: String) = object : ChunkedUploader.Listener {
        override fun onStarted(uploadId: String) {
            queue.update(localId) { it.copy(uploadId = uploadId, completed = false, sentBytes = 0) }
        }

        override fun onProgress(sentBytes: Long, totalBytes: Long) {
            queue.update(localId) { it.copy(sentBytes = sentBytes) }?.let(onProgress)
        }

        override fun onCompleted(uploadId: String) {
            queue.update(localId) { it.copy(completed = true, sentBytes = it.size, state = State.PROCESSING) }
        }

        override fun onRestart() {
            queue.update(localId) { it.copy(uploadId = null, completed = false, sentBytes = 0) }
        }

        override fun isCancelled() = cancelled()
    }

    private fun finish(localId: String, change: (QueuedUpload) -> QueuedUpload) {
        queue.update(localId) { change(it).copy(notBefore = 0) }?.let(onFinished)
    }

    private fun QueuedUpload.failed(reason: FailureReason, detail: String) =
        copy(state = State.FAILED, failure = reason.name, detail = detail)

    private companion object {
        /** A photo or import still processing after the uploader's polling: look again in a minute. */
        const val PROCESSING_RECHECK_MS = 60_000L
    }
}
