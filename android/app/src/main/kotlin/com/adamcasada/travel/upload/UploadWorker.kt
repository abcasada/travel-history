package com.adamcasada.travel.upload

import android.content.Context
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.work.ForegroundInfo
import androidx.work.Worker
import androidx.work.WorkerParameters
import com.adamcasada.travel.TravelApp

/**
 * Android 8–13, and the delayed retry on every version: runs the queue as WorkManager work.
 * Expedited work (started while the app is on screen) runs as a `dataSync` foreground service
 * with a progress notification; a delayed retry runs as plain background work.
 */
class UploadWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    private val app = applicationContext as TravelApp
    private val expedited = inputData.getBoolean(KEY_EXPEDITED, false)

    override fun doWork(): Result {
        val decision = app.uploadRun.run(
            cancelled = { isStopped },
            onProgress = { if (expedited) app.notifications.updateProgress(it) },
        )
        // A stopped worker is retried by WorkManager itself; the others may ask for a later run.
        if (!isStopped) app.scheduler.later(decision)
        return Result.success()
    }

    /** Required for expedited work before Android 12, which runs as a foreground service. */
    override fun getForegroundInfo(): ForegroundInfo {
        val notification = app.notifications.progress(null)
        return if (Build.VERSION.SDK_INT >= 29) {
            ForegroundInfo(UploadNotifications.PROGRESS_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            ForegroundInfo(UploadNotifications.PROGRESS_ID, notification)
        }
    }

    companion object {
        const val KEY_EXPEDITED = "expedited"
    }
}
