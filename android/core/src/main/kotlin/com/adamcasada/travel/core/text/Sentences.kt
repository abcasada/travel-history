package com.adamcasada.travel.core.text

import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.upload.FailureReason

/**
 * Every sentence the upload list and the notifications show, written for people: what happened
 * and what to do next. They live here rather than in `strings.xml` because they depend on counts
 * and on the server's own sentences, and this is what the JVM tests can check
 * (docs/design/android-patterns.md "Writing"). The server's `detail` is already written for
 * people and is shown as it is. A trip picked from the list is named by its title, one typed as
 * a number is "trip 12".
 */
object Sentences {
    fun photos(n: Int) = if (n == 1) "1 photo" else "$n photos"

    fun trip(tripId: Long, title: String = "") = if (title.isBlank()) "trip $tripId" else "“${title.trim()}”"

    fun trip(item: QueuedUpload) = trip(item.tripId, item.tripTitle)

    /** What a failed item says, ending with what to do. */
    fun failure(item: QueuedUpload): String {
        if (item.isTimeline) return timelineFailure(item)
        val trip = trip(item)
        val detail = item.detail.trim().trimEnd('.').takeIf { it.isNotEmpty() }
        return when (reasonOf(item)) {
            FailureReason.TRIP_UNAVAILABLE ->
                if (item.tripTitle.isBlank()) {
                    "Photos can't be added to $trip: it doesn't exist, or this account can't add photos to it. " +
                        "Check the number on the trip's page, then remove this and share the photo again."
                } else {
                    "Photos can't be added to $trip any more: it was deleted or handed on, or this account was taken off it. " +
                        "Remove this and share the photo again to another trip."
                }
            FailureReason.LIMIT_REACHED ->
                "This account has reached the photo limit for $trip" + (detail?.let { " ($it)" } ?: "") +
                    ". Remove this photo, or ask the trip's owner to raise the limit."
            FailureReason.REJECTED ->
                "The server refused this photo" + (detail?.let { ": $it" } ?: "") + ". Retrying won't change that."
            FailureReason.PROCESSING_FAILED ->
                "The server couldn't make a photo from this file" + (detail?.let { ": $it" } ?: "") +
                    ". Remove it, or retry if the file is fine."
            FailureReason.TOO_MANY_RESTARTS ->
                "The server kept losing this upload. Retry it later."
            FailureReason.FILE_MISSING ->
                "The copy of this photo on the phone is gone. Remove this and share the photo again."
            null -> "This photo couldn't be added" + (detail?.let { ": $it" } ?: "") + ". Retry it, or remove it."
        }
    }

    /** A Timeline export's failure (D-430); the trip reasons don't occur for it. */
    private fun timelineFailure(item: QueuedUpload): String {
        val detail = item.detail.trim().trimEnd('.').takeIf { it.isNotEmpty() }
        return when (reasonOf(item)) {
            FailureReason.REJECTED ->
                "The server refused this file" + (detail?.let { ": $it" } ?: "") + ". Retrying won't change that."
            FailureReason.PROCESSING_FAILED ->
                "The server couldn't import this file" + (detail?.let { ": $it" } ?: "") +
                    ". Check that it is the Timeline export, then remove this and pick it again."
            FailureReason.TOO_MANY_RESTARTS -> "The server kept losing this upload. Retry it later."
            FailureReason.FILE_MISSING ->
                "The copy of this file on the phone is gone. Remove this and pick the export again."
            else -> "This file couldn't be imported" + (detail?.let { ": $it" } ?: "") + ". Retry it, or remove it."
        }
    }

    /** One line saying where an item stands. */
    fun status(item: QueuedUpload): String = when (item.state) {
        State.QUEUED -> "Waiting to start."
        State.SENDING -> "Sending, ${percent(item)}%."
        State.WAITING -> "Couldn't finish just now; it will try again soon." +
            (item.detail.trim().takeIf { it.isNotEmpty() }?.let { " ($it)" } ?: "")
        State.PROCESSING ->
            if (item.isTimeline) "Sent. The server is importing it into your history." else "Sent. The server is preparing the photo."
        State.NEEDS_PAIRING -> "Paused. Pair this phone again to continue."
        State.DONE -> when {
            !item.isTimeline -> "Added to ${trip(item)}."
            item.duplicate -> "Already imported: the server had this exact file, so nothing changed."
            else -> "Imported into your location history. The Imports page in Travel shows what it added."
        }
        State.FAILED -> failure(item)
    }

    /** What the list calls an item: the photo and its trip, or the Timeline export. */
    fun title(item: QueuedUpload): String =
        if (item.isTimeline) "Timeline export (${item.displayName})" else "${item.displayName} to ${trip(item)}"

    fun percent(item: QueuedUpload): Int =
        if (item.size <= 0) 0 else (item.sentBytes * 100 / item.size).toInt().coerceIn(0, 100)

    fun reasonOf(item: QueuedUpload): FailureReason? =
        FailureReason.entries.firstOrNull { it.name == item.failure }
}

/** What the upload list shows for one item, and what its buttons may do. */
data class UploadRow(
    val localId: String,
    val title: String,
    val status: String,
    /** 0–100 while sending, else null. */
    val progress: Int?,
    val canRetry: Boolean,
    /** Everything but a photo being sent right now can be removed. */
    val canRemove: Boolean,
    val failed: Boolean,
) {
    companion object {
        fun of(item: QueuedUpload): UploadRow {
            val failed = item.state == State.FAILED
            return UploadRow(
                localId = item.localId,
                title = Sentences.title(item),
                status = Sentences.status(item),
                progress = if (item.state == State.SENDING) Sentences.percent(item) else null,
                canRetry = failed && Sentences.reasonOf(item) != FailureReason.FILE_MISSING,
                canRemove = item.state != State.SENDING,
                failed = failed,
            )
        }
    }
}
