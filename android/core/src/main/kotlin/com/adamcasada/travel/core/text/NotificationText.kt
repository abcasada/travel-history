package com.adamcasada.travel.core.text

import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadQueue

/** One trip's finished photos in a batch: what the result notification tells. */
data class TripResult(
    val tripId: Long,
    val added: Int,
    val failed: Int,
    val firstFailure: QueuedUpload?,
    val tripTitle: String = "",
)

data class NotificationText(val title: String, val body: String)

/** Progress shown in the job's own notification. [percent] is null when nothing is being sent. */
data class ProgressText(val title: String, val body: String, val percent: Int?)

object ResultReporter {
    /**
     * The finished items nobody was told about, grouped by trip (one notification each), and marks
     * them told. Only when nothing is left to send: while more photos are on their way the person
     * sees the progress notification, then one result for the batch.
     */
    fun collect(queue: UploadQueue): List<TripResult> {
        if (queue.hasRunnable()) return emptyList()
        val items = queue.unreported()
        items.forEach { item -> queue.update(item.localId) { it.copy(reported = true) } }
        return items.groupBy { it.tripId }.map { (tripId, group) ->
            TripResult(
                tripId = tripId,
                tripTitle = group.firstOrNull { it.tripTitle.isNotBlank() }?.tripTitle.orEmpty(),
                added = group.count { it.state == State.DONE },
                failed = group.count { it.state == State.FAILED },
                firstFailure = group.firstOrNull { it.state == State.FAILED },
            )
        }
    }
}

object NotificationTexts {
    fun result(result: TripResult): NotificationText {
        val trip = Sentences.trip(result.tripId, result.tripTitle)
        val failure = result.firstFailure?.let { Sentences.failure(it) }.orEmpty()
        return when {
            result.failed == 0 -> NotificationText("${Sentences.photos(result.added)} added to $trip", "Tap to open the trip.")
            result.added == 0 ->
                NotificationText(
                    if (result.failed == 1) "A photo couldn't be added to $trip" else "${Sentences.photos(result.failed)} couldn't be added to $trip",
                    failure,
                )
            else ->
                NotificationText(
                    "${Sentences.photos(result.added)} added to $trip, ${result.failed} couldn't be",
                    failure,
                )
        }
    }

    fun paused() = NotificationText(
        "Photo uploads are paused",
        "The server no longer accepts this phone. Open Travel and pair it again to continue.",
    )

    fun progress(items: List<QueuedUpload>): ProgressText {
        val open = items.filter { !it.state.finished && it.state != State.NEEDS_PAIRING }
        val current = open.firstOrNull { it.state == State.SENDING } ?: open.firstOrNull()
        val title = when {
            open.isEmpty() -> "Sending photos"
            open.size == 1 -> "Sending a photo to ${Sentences.trip(open[0])}"
            else -> "Sending ${open.size} photos"
        }
        val body = when {
            current == null -> ""
            current.state == State.SENDING -> "${current.displayName}, ${Sentences.percent(current)}%"
            current.state == State.PROCESSING -> "${current.displayName}, waiting for the server"
            else -> current.displayName
        }
        return ProgressText(title, body, current?.takeIf { it.state == State.SENDING }?.let { Sentences.percent(it) })
    }
}
