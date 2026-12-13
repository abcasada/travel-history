package com.adamcasada.travel.core.queue

import java.io.IOException
import java.io.InputStream
import java.util.UUID

/** A shared photo copied into the outbox but not yet in the queue (waiting for the trip). */
data class StagedFile(val localId: String, val size: Long, val displayName: String)

/** The picked file isn't JSON, so it can't be a Timeline export. */
class NotTimelineException : IOException("not a Timeline export")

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
    fun stage(displayName: String, input: InputStream, maxBytes: Long = FileOutbox.MAX_COPY_BYTES): StagedFile {
        val id = newId()
        val size = outbox.save(id, input, maxBytes)
        if (size == 0L) {
            outbox.delete(id)
            throw IOException("the file is empty")
        }
        return StagedFile(id, size, displayName.ifBlank { "photo" }.take(MAX_NAME))
    }

    /**
     * The person picked a Timeline export (D-430): copy it, check that it is JSON at all, and
     * queue it for the account's history. [maxBytes] is the server's limit for one file. Throws
     * [NotTimelineException] for a file that can't be one, [IOException] if it can't be read or
     * saved; nothing stays in the outbox then.
     */
    fun enqueueTimeline(displayName: String, input: InputStream, maxBytes: Long): QueuedUpload {
        val staged = stage(displayName.ifBlank { "Timeline.json" }, input, maxBytes)
        val json = try {
            outbox.source(staged.localId)?.open(0, minOf(staged.size, HEAD_BYTES))?.use { looksLikeJson(it.readBytes()) } ?: false
        } catch (e: IOException) {
            discard(listOf(staged))
            throw e
        }
        if (!json) {
            discard(listOf(staged))
            throw NotTimelineException()
        }
        val item = QueuedUpload(
            localId = staged.localId,
            tripId = 0,
            file = staged.localId,
            size = staged.size,
            displayName = staged.displayName,
            createdAt = clock(),
            kind = QueuedUpload.Kind.TIMELINE,
        )
        queue.add(item)
        return item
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

    companion object {
        /**
         * A Timeline export is a JSON object (Android) or array (iPhone): the first character
         * after a byte-order mark and white space is `{` or `[`.
         */
        fun looksLikeJson(head: ByteArray): Boolean {
            var i = 0
            if (head.size >= 3 && head[0] == 0xEF.toByte() && head[1] == 0xBB.toByte() && head[2] == 0xBF.toByte()) i = 3
            while (i < head.size && head[i].toInt().toChar() in " \t\r\n") i++
            return i < head.size && (head[i] == '{'.code.toByte() || head[i] == '['.code.toByte())
        }

        private const val HEAD_BYTES = 1024L
        private const val MAX_NAME = 120
        private const val KEEP_DONE_MS = 7L * 24 * 60 * 60 * 1000
    }
}
