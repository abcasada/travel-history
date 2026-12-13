package com.adamcasada.travel.upload

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.adamcasada.travel.MainActivity
import com.adamcasada.travel.R
import com.adamcasada.travel.core.text.NotificationTexts
import com.adamcasada.travel.core.text.ProgressText
import com.adamcasada.travel.core.text.TripResult

/**
 * The upload job's progress notification and the one result per batch
 * (docs/design/android-patterns.md "Background work"). The wording comes from `:core`
 * (`NotificationTexts`, tested on the JVM); this only puts it on the screen. Uploads work
 * without the notification permission: the system just doesn't show these.
 */
class UploadNotifications(private val context: Context) {
    private val manager = context.getSystemService(NotificationManager::class.java)

    fun createChannels() {
        manager.createNotificationChannel(
            NotificationChannel(PROGRESS_CHANNEL, context.getString(R.string.channel_progress), NotificationManager.IMPORTANCE_LOW),
        )
        manager.createNotificationChannel(
            NotificationChannel(RESULT_CHANNEL, context.getString(R.string.channel_results), NotificationManager.IMPORTANCE_DEFAULT),
        )
    }

    /** The notification a running job shows; [text] is null before the first progress. */
    fun progress(text: ProgressText?): Notification {
        createChannels()
        val title = text?.title ?: context.getString(R.string.progress_starting)
        val builder = NotificationCompat.Builder(context, PROGRESS_CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentIntent(openApp())
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
        if (text != null && text.body.isNotEmpty()) builder.setContentText(text.body)
        val percent = text?.percent
        if (percent != null) builder.setProgress(100, percent, false) else builder.setProgress(0, 0, true)
        return builder.build()
    }

    /** Updates the progress notification of a foreground service (the WorkManager path). */
    fun updateProgress(text: ProgressText) {
        if (canPost()) manager.notify(PROGRESS_ID, progress(text))
    }

    /**
     * One notification per trip, and one for Timeline exports; tapping it opens the trip's page
     * (or the Imports page) in the browser.
     */
    fun showResult(result: TripResult, server: String?) {
        if (!canPost()) return
        createChannels()
        val text = NotificationTexts.result(result)
        val builder = NotificationCompat.Builder(context, RESULT_CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(text.title)
            .setContentText(text.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text.body))
            .setAutoCancel(true)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
        if (server != null && result.added > 0) {
            // A Timeline export's result is on the Imports page (D-430), a photo's on its trip.
            val page = if (result.timeline) "$server/app/imports" else "$server/app/trips/${result.tripId}"
            val view = Intent(Intent.ACTION_VIEW, Uri.parse(page))
            builder.setContentIntent(PendingIntent.getActivity(context, 0, view, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        } else {
            builder.setContentIntent(openApp())
        }
        val id = if (result.timeline) TIMELINE_RESULT_ID else RESULT_BASE_ID + (result.tripId % 100_000).toInt()
        manager.notify(id, builder.build())
    }

    fun showPaused() {
        if (!canPost()) return
        createChannels()
        val text = NotificationTexts.paused()
        manager.notify(
            PAUSED_ID,
            NotificationCompat.Builder(context, RESULT_CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(text.title)
                .setContentText(text.body)
                .setStyle(NotificationCompat.BigTextStyle().bigText(text.body))
                .setAutoCancel(true)
                .setContentIntent(openApp())
                .build(),
        )
    }

    fun clearPaused() = manager.cancel(PAUSED_ID)

    private fun openApp(): PendingIntent =
        PendingIntent.getActivity(context, 1, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)

    private fun canPost() =
        android.os.Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    companion object {
        const val PROGRESS_CHANNEL = "upload_progress"
        const val RESULT_CHANNEL = "upload_results"
        const val PROGRESS_ID = 1
        const val PAUSED_ID = 2
        const val TIMELINE_RESULT_ID = 3
        const val RESULT_BASE_ID = 1000
    }
}
