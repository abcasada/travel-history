package com.adamcasada.travel.upload

import android.app.job.JobInfo
import android.app.job.JobScheduler
import android.content.ComponentName
import android.content.Context
import android.os.Build
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkManager
import com.adamcasada.travel.core.queue.RunDecision
import com.adamcasada.travel.core.queue.RunnerKind
import com.adamcasada.travel.core.queue.UploadQueue
import java.util.concurrent.TimeUnit

/**
 * Starts the queue's runner: a user-initiated data transfer job on Android 14+, expedited
 * WorkManager work before (`RunnerKind`, tested). [start] is for the moment the person does
 * something (shares photos, taps Retry, pairs) while the app is on screen, which is the only
 * time the system lets an app start a user-initiated job. [later] is for the runners themselves,
 * to run again after a wait: ordinary background work with a network constraint.
 */
class UploadScheduler(private val context: Context, private val queue: UploadQueue) {
    fun start() {
        if (!queue.hasRunnable()) return
        when (RunnerKind.forSdk(Build.VERSION.SDK_INT)) {
            RunnerKind.USER_INITIATED_JOB -> if (!startJob()) startExpeditedWork()
            RunnerKind.EXPEDITED_WORK -> startExpeditedWork()
        }
    }

    /** After a run: run again when [decision] says (a retry wait, or the server still processing). */
    fun later(decision: RunDecision) {
        val delay = decision.delayMillis(System.currentTimeMillis()) ?: return
        val request = OneTimeWorkRequestBuilder<UploadWorker>()
            .setInitialDelay(maxOf(delay, MIN_LATER_MS), TimeUnit.MILLISECONDS)
            .setConstraints(CONNECTED)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        // The newest decision wins. When the delayed work itself asks, replacing cancels the
        // work that is just finishing, which is harmless.
        WorkManager.getInstance(context).enqueueUniqueWork(LATER_WORK, ExistingWorkPolicy.REPLACE, request)
    }

    private fun startExpeditedWork() {
        val request = OneTimeWorkRequestBuilder<UploadWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .setConstraints(CONNECTED)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .setInputData(Data.Builder().putBoolean(UploadWorker.KEY_EXPEDITED, true).build())
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(NOW_WORK, ExistingWorkPolicy.KEEP, request)
    }

    /** False when the system refused (not on screen, or no permission): the caller falls back. */
    private fun startJob(): Boolean {
        val jobs = context.getSystemService(JobScheduler::class.java)
        // A job already pending or running picks up the new photos itself.
        if (jobs.getPendingJob(JOB_ID) != null) return true
        val upload = queue.all().filter { it.state.finished.not() }.sumOf { it.size - it.sentBytes }.coerceAtLeast(0)
        val info = JobInfo.Builder(JOB_ID, ComponentName(context, UploadJobService::class.java))
            .setUserInitiated(true)
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
            .setEstimatedNetworkBytes(ESTIMATED_DOWNLOAD_BYTES, upload)
            .setBackoffCriteria(30_000, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
            .build()
        return try {
            jobs.schedule(info) == JobScheduler.RESULT_SUCCESS
        } catch (_: SecurityException) {
            false
        } catch (_: IllegalArgumentException) {
            false
        }
    }

    companion object {
        const val JOB_ID = 4501
        private const val NOW_WORK = "upload-now"
        private const val LATER_WORK = "upload-later"
        private const val ESTIMATED_DOWNLOAD_BYTES = 16L * 1024
        private const val MIN_LATER_MS = 5_000L
        private val CONNECTED = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
    }
}
