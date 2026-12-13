package com.adamcasada.travel.upload

import com.adamcasada.travel.core.pairing.PairingStore
import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.RunDecision
import com.adamcasada.travel.core.queue.UploadEngine
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.core.text.NotificationTexts
import com.adamcasada.travel.core.text.ProgressText
import com.adamcasada.travel.core.text.ResultReporter
import java.util.concurrent.atomic.AtomicBoolean

/**
 * What both runners do: one run of the queue, with the result notifications afterwards. Only one
 * run at a time in the process (the Android 14 job, expedited work and the delayed retry may all
 * be started): a second caller returns at once, because the run in progress picks up everything
 * that is queued, including what arrives while it runs.
 */
class UploadRun(
    private val engine: UploadEngine,
    private val queue: UploadQueue,
    private val pairings: PairingStore,
    private val notifications: UploadNotifications,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val running = AtomicBoolean(false)

    /** Blocking; call off the main thread. Returns what the scheduler should do next. */
    fun run(cancelled: () -> Boolean, onProgress: (ProgressText) -> Unit): RunDecision {
        if (!running.compareAndSet(false, true)) return RunDecision.Idle
        try {
            val pairing = pairings.load()
            var decision: RunDecision
            var rounds = 0
            do {
                val result = engine.runOnce(pairing, cancelled) { onProgress(NotificationTexts.progress(queue.all())) }
                decision = result.decision
                // Photos queued while this run was busy are due now: go round again here
                // rather than ask the scheduler (a user-initiated job can't be scheduled from the background).
                val again = decision is RunDecision.RunAgainAt && decision.delayMillis(clock()) == 0L
            } while (again && !cancelled() && ++rounds < MAX_ROUNDS)

            ResultReporter.collect(queue).forEach { notifications.showResult(it, pairing?.server) }
            if (decision == RunDecision.NeedsPairing && queue.all().any { it.state == QueuedUpload.State.NEEDS_PAIRING }) {
                notifications.showPaused()
            }
            return decision
        } finally {
            running.set(false)
        }
    }

    private companion object {
        const val MAX_ROUNDS = 50
    }
}
