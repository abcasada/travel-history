package com.adamcasada.travel.upload

import android.app.job.JobParameters
import android.app.job.JobService
import androidx.annotation.RequiresApi
import com.adamcasada.travel.TravelApp
import com.adamcasada.travel.core.queue.RunDecision

/**
 * Android 14+: a user-initiated data transfer job. The system shows the notification it is given
 * until the job ends, lets it run as long as the transfer takes, and asks to stop it when the
 * person does (the notification's Stop button, or the system's task manager): the stop signal
 * ends the current chunk's run and the next run resumes from the server's record.
 */
@RequiresApi(34)
class UploadJobService : JobService() {
    @Volatile
    private var stopped = false

    override fun onStartJob(params: JobParameters): Boolean {
        stopped = false
        val app = application as TravelApp
        setNotification(params, UploadNotifications.PROGRESS_ID, app.notifications.progress(null), JOB_END_NOTIFICATION_POLICY_REMOVE)
        Thread({
            val decision = app.uploadRun.run(
                cancelled = { stopped },
                onProgress = {
                    setNotification(params, UploadNotifications.PROGRESS_ID, app.notifications.progress(it), JOB_END_NOTIFICATION_POLICY_REMOVE)
                },
            )
            if (!stopped) {
                // Waits (rate limits, outages, a server still processing) go to ordinary work:
                // it runs at the time the runner asked for, not on the job's own backoff.
                if (decision != RunDecision.Interrupted) app.scheduler.later(decision)
                jobFinished(params, false)
            }
        }, "upload-job").start()
        return true
    }

    /** The system or the person stopped the job: the run ends, and the system runs it again. */
    override fun onStopJob(params: JobParameters): Boolean {
        stopped = true
        return true
    }
}
