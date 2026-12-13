package com.adamcasada.travel.core.queue

import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.upload.ChunkedUploader
import com.adamcasada.travel.core.upload.RetryPolicy
import com.adamcasada.travel.core.upload.Sleeper

/** What the scheduler should do after a run. */
sealed interface RunDecision {
    /** Nothing waits. */
    data object Idle : RunDecision

    /** Run again at [at] (epoch ms): a retry wait, or the server still processing. */
    data class RunAgainAt(val at: Long) : RunDecision

    /** The token was refused or the phone isn't paired: don't schedule until it's paired again. */
    data object NeedsPairing : RunDecision

    /** The system stopped the run (or the person cancelled): run again soon, the work resumes. */
    data object Interrupted : RunDecision

    /**
     * How long the scheduler should wait, in milliseconds, or null for none (no further run).
     * An interrupted run starts again after [INTERRUPTED_DELAY_MS]: the system, not a fault,
     * ended it.
     */
    fun delayMillis(now: Long): Long? = when (this) {
        Idle, NeedsPairing -> null
        is RunAgainAt -> maxOf(0, at - now)
        Interrupted -> INTERRUPTED_DELAY_MS
    }

    companion object {
        const val INTERRUPTED_DELAY_MS = 15_000L

        fun of(summary: QueueRunner.Summary, stopped: Boolean): RunDecision = when {
            summary.unpaired -> NeedsPairing
            stopped -> Interrupted
            summary.nextRunAt != null -> RunAgainAt(summary.nextRunAt)
            else -> Idle
        }
    }
}

/**
 * One pass of the queue as the jobs run it: builds the uploader for the current pairing, runs
 * [QueueRunner] and turns its summary into a [RunDecision]. Both runners (the Android 14 job and
 * the WorkManager worker) call only this.
 */
class UploadEngine(
    private val manager: UploadManager,
    private val apiFor: (Pairing) -> UploadApi,
    private val clock: () -> Long = System::currentTimeMillis,
    private val sleeper: Sleeper = Sleeper.REAL,
    private val policy: RetryPolicy = RetryPolicy(),
) {
    data class Result(val summary: QueueRunner.Summary, val decision: RunDecision)

    private val queue get() = manager.queue

    /** Blocking; call from a background thread. [pairing] is null when the phone isn't paired. */
    fun runOnce(pairing: Pairing?, cancelled: () -> Boolean, onProgress: (QueuedUpload) -> Unit): Result {
        if (pairing == null) {
            queue.updateAll { if (it.state.finished) it else it.copy(state = QueuedUpload.State.NEEDS_PAIRING) }
            return Result(QueueRunner.Summary(0, 0, unpaired = true, nextRunAt = null), RunDecision.NeedsPairing)
        }
        val runner = QueueRunner(
            queue = queue,
            uploader = ChunkedUploader(apiFor(pairing), sleeper, policy),
            sources = manager::source,
            clock = clock,
            cancelled = cancelled,
            onFinished = manager::onFinished,
            onProgress = onProgress,
        )
        val summary = runner.runOnce()
        return Result(summary, RunDecision.of(summary, stopped = cancelled() && queue.hasRunnable()))
    }
}
