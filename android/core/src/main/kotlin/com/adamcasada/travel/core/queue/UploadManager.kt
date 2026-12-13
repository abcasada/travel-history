package com.adamcasada.travel.core.queue

import java.io.IOException
import java.io.InputStream
import java.util.UUID

/** A shared photo copied into the outbox but not yet in the queue (waiting for the trip). */
data class StagedFile(val localId: String, val size: Long, val displayName: String)

/**
 * What the screens do to the queue: stage shared files, queue them for a trip, retry, remove,
 * and tidy up. Keeps the queue and the outbox in step: a copy exists exactly while some item may
 * still need it (docs/design/android-patterns.md "Background work").
 */
class UploadManager(
    val queue: UploadQueue,
    private val outbox: FileOutbox,
    private val clock: () -> Long = System::currentTimeMillis,
    private val newId: () -> String = { UUID.randomUUID().toString() },
) {
    /** Copies a shared file into the outbox. Throws [IOException] if it can't be read or saved. */
    fun stage(displayName: String, input: InputStream): StagedFile {
        val id = newId()
        val size = outbox.save(id, input)
        if (size == 0L) {
            outbox.delete(id)
            throw IOException("the file is empty")
        }
        return StagedFile(id, size, displayName.ifBlank { "photo" }.take(MAX_NAME))
    }

    /** The person chose a trip: queue the staged files for it. */
    fun enqueue(tripId: Long, staged: List<StagedFile>, tripTitle: String = "") {
        val now = clock()
        queue.addAll(
            staged.map {
                QueuedUpload(
                    localId = it.localId,
                    tripId = tripId,
                    tripTitle = tripTitle,
                    file = it.localId,
                    size = it.size,
                    displayName = it.displayName,
                    createdAt = now,
                )
            },
        )
    }

    /** The person backed out: delete the staged copies. */
    fun discard(staged: List<StagedFile>) = staged.forEach { outbox.delete(it.localId) }

    fun retry(localId: String): Boolean = queue.retry(localId)

    /** Removes an item and its copy. A photo being sent right now isn't removed (the row has no button). */
    fun remove(localId: String) {
        val item = queue.get(localId) ?: return
        queue.remove(localId)
        outbox.delete(item.file)
    }

    /** A finished item no longer needs its copy; a failed one keeps it so Retry works. */
    fun onFinished(item: QueuedUpload) {
        if (item.state == QueuedUpload.State.DONE) outbox.delete(item.file)
    }

    fun clearDone(): Int = queue.clearDone()

    /** At launch: delete copies nothing refers to, and rows added long ago. */
    fun sweep(): Int {
        val now = clock()
        queue.clearDone(olderThan = now - KEEP_DONE_MS)
        return outbox.sweep(queue.all().map { it.file }.toSet(), now)
    }

    fun source(item: QueuedUpload) = outbox.source(item.file)

    private companion object {
        const val MAX_NAME = 120
        const val KEEP_DONE_MS = 7L * 24 * 60 * 60 * 1000
    }
}
