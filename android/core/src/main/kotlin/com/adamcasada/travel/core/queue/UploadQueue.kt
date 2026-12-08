package com.adamcasada.travel.core.queue

import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json

/**
 * One file waiting to go to a trip. Kept on the device only: [displayName] (the shared file's
 * name, for notifications) is never sent; the server learns the trip id, the size and the bytes.
 */
@Serializable
data class QueuedUpload(
    val localId: String,
    val tripId: Long,
    /** The copy's name in the app's private outbox directory. */
    val file: String,
    val size: Long,
    val displayName: String,
    val state: State = State.QUEUED,
    /** The server's upload id once started: a later run resumes it instead of starting another. */
    val uploadId: String? = null,
    /** Complete was accepted; only the result is missing. */
    val completed: Boolean = false,
    val sentBytes: Long = 0,
    /** Runs that ended in [State.WAITING]; shown, and used for the scheduler's backoff. */
    val attempts: Int = 0,
    /** Not before this time (epoch milliseconds) after a rate limit or an outage. */
    val notBefore: Long = 0,
    /** The failure's reason (a `FailureReason` name) and the server's sentence, for the person. */
    val failure: String = "",
    val detail: String = "",
    val mediaId: Long? = null,
    val createdAt: Long = 0,
) {
    @Serializable
    enum class State {
        /** Waiting for its first run. */
        QUEUED,

        /** Being sent, or interrupted while being sent (resumes). */
        SENDING,

        /** Waiting for a retry after a passing problem. */
        WAITING,

        /** Every byte arrived; the server is still making the photo. */
        PROCESSING,

        /** Paused until the device is paired again (the token was refused). */
        NEEDS_PAIRING,
        DONE,
        FAILED,
        ;

        val finished: Boolean get() = this == DONE || this == FAILED
    }
}

/** Where the queue is kept: one small file (the app's AtomicFile; a map in tests). */
interface QueueStore {
    fun read(): String?

    fun write(text: String)
}

/**
 * The persisted list of uploads, in the order they were shared. Every change is written through
 * before it returns, so a killed process loses nothing it reported. Thread-safe within a process.
 */
class UploadQueue(private val store: QueueStore) {
    private val lock = Any()

    fun all(): List<QueuedUpload> = synchronized(lock) { load() }

    fun get(localId: String): QueuedUpload? = all().firstOrNull { it.localId == localId }

    fun add(item: QueuedUpload) = synchronized(lock) {
        val items = load()
        require(items.none { it.localId == item.localId }) { "duplicate local id" }
        save(items + item)
    }

    /** Applies [change] to the item and returns the new value (null if it's gone). */
    fun update(localId: String, change: (QueuedUpload) -> QueuedUpload): QueuedUpload? = synchronized(lock) {
        val items = load()
        val index = items.indexOfFirst { it.localId == localId }
        if (index < 0) return null
        val updated = change(items[index])
        save(items.toMutableList().also { it[index] = updated })
        updated
    }

    fun updateAll(change: (QueuedUpload) -> QueuedUpload) = synchronized(lock) { save(load().map(change)) }

    /**
     * After pairing again: everything paused for pairing starts afresh. Uploads started with the
     * old token can't be resumed with the new one (404), and revoking the old token failed those
     * the server was still processing, so sending them again makes no duplicates.
     */
    fun resumeAfterPairing() = synchronized(lock) {
        save(
            load().map {
                if (it.state != QueuedUpload.State.NEEDS_PAIRING) {
                    it
                } else {
                    it.copy(state = QueuedUpload.State.QUEUED, uploadId = null, completed = false, sentBytes = 0, notBefore = 0)
                }
            },
        )
    }

    fun remove(localId: String) = synchronized(lock) { save(load().filterNot { it.localId == localId }) }

    /** Items a run should work on now, oldest first. */
    fun runnable(now: Long): List<QueuedUpload> =
        all().filter {
            it.state in RUNNABLE && it.notBefore <= now
        }

    /** The earliest time something becomes runnable, or null if nothing is waiting. */
    fun nextWake(now: Long): Long? =
        all().filter { it.state in RUNNABLE }.minOfOrNull { maxOf(it.notBefore, now) }

    private fun load(): List<QueuedUpload> {
        val text = store.read() ?: return emptyList()
        return try {
            JSON.decodeFromString<QueueFile>(text).items
        } catch (_: SerializationException) {
            // A damaged queue file: start empty rather than crash at every launch. The outbox
            // copies stay until the cleanup finds them unreferenced.
            emptyList()
        } catch (_: IllegalArgumentException) {
            emptyList()
        }
    }

    private fun save(items: List<QueuedUpload>) = store.write(JSON.encodeToString(QueueFile(items = items)))

    @Serializable
    private data class QueueFile(val version: Int = 1, val items: List<QueuedUpload>)

    private companion object {
        val RUNNABLE = setOf(
            QueuedUpload.State.QUEUED,
            QueuedUpload.State.SENDING,
            QueuedUpload.State.WAITING,
            QueuedUpload.State.PROCESSING,
        )
        val JSON = Json {
            ignoreUnknownKeys = true
            encodeDefaults = true
        }
    }
}
