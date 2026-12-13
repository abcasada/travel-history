package com.adamcasada.travel.imports

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.adamcasada.travel.core.api.ApiException
import com.adamcasada.travel.core.api.ImportLimits
import com.adamcasada.travel.core.queue.NotTimelineException
import com.adamcasada.travel.core.queue.TooLargeException
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.share.SharedFiles
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException

/**
 * What this phone's pairing may import (`import_limits` of `GET /companion/session`, D-430):
 * null when the device wasn't given Timeline uploads. Blocking; throws `ApiException`.
 */
fun interface ImportAccess {
    fun limits(): ImportLimits?
}

enum class TimelineAccess {
    /** Not known yet, or the server couldn't be asked: the button stays hidden. */
    UNKNOWN,
    ALLOWED,

    /** Paired without Timeline uploads: the screen says how to get them. */
    NOT_ALLOWED,
}

enum class TimelineMessage {
    /** Queued; the upload list shows it from now on. */
    QUEUED,

    /** Not JSON, so not a Timeline export. */
    NOT_JSON,

    /** Larger than the server takes. */
    TOO_LARGE,

    /** The picked file couldn't be read, or the phone couldn't keep a copy. */
    UNREADABLE,
}

data class TimelineUiState(
    val access: TimelineAccess = TimelineAccess.UNKNOWN,
    val maxBytes: Long = 0,
    val copying: Boolean = false,
    val message: TimelineMessage? = null,
)

/**
 * "Upload a Timeline export" on the paired screen (D-430): the person picks the export in the
 * system file picker; this copies that one file into the outbox and queues it, and the upload job
 * sends it like a photo (same uploader, queue, progress and one result notification). Nothing
 * but the picked file is read. Blocking work runs on [io].
 */
class TimelineImportViewModel(
    private val manager: UploadManager,
    private val files: SharedFiles,
    private val access: ImportAccess,
    private val io: CoroutineDispatcher,
    /** Starts the upload job (the app is on screen); called on [io]. */
    private val start: () -> Unit = {},
) : ViewModel() {
    private val _state = MutableStateFlow(TimelineUiState())
    val state: StateFlow<TimelineUiState> = _state.asStateFlow()

    private val _queued = MutableSharedFlow<Unit>(extraBufferCapacity = 1, onBufferOverflow = BufferOverflow.DROP_OLDEST)

    /** Fires when a file was queued (the activity asks for notifications then). */
    val queued: SharedFlow<Unit> = _queued.asSharedFlow()

    /** Asks the server what this pairing may import; call after pairing and on each check. */
    fun refresh() {
        viewModelScope.launch {
            val limits = try {
                withContext(io) { access.limits() }
            } catch (_: ApiException) {
                _state.update { it.copy(access = TimelineAccess.UNKNOWN) }
                return@launch
            }
            _state.update {
                if (limits == null) {
                    it.copy(access = TimelineAccess.NOT_ALLOWED, maxBytes = 0)
                } else {
                    it.copy(access = TimelineAccess.ALLOWED, maxBytes = limits.maxBytes)
                }
            }
        }
    }

    /** Unpaired: forget what the old pairing could do. */
    fun reset() = _state.update { TimelineUiState() }

    /** The system picker returned [uri] (a content URI the person chose). */
    fun picked(uri: String) {
        val current = _state.value
        if (current.access != TimelineAccess.ALLOWED || current.copying) return
        _state.update { it.copy(copying = true, message = null) }
        viewModelScope.launch {
            val message = withContext(io) { queue(uri, current.maxBytes) }
            _state.update { it.copy(copying = false, message = message) }
            if (message == TimelineMessage.QUEUED) _queued.tryEmit(Unit)
        }
    }

    fun dismissMessage() = _state.update { it.copy(message = null) }

    private fun queue(uri: String, maxBytes: Long): TimelineMessage =
        try {
            val input = files.open(uri) ?: return TimelineMessage.UNREADABLE
            input.use { manager.enqueueTimeline(files.displayName(uri), it, maxBytes) }
            start()
            TimelineMessage.QUEUED
        } catch (_: NotTimelineException) {
            TimelineMessage.NOT_JSON
        } catch (_: TooLargeException) {
            TimelineMessage.TOO_LARGE
        } catch (_: IOException) {
            TimelineMessage.UNREADABLE
        } catch (_: SecurityException) {
            // The picker's grant was withdrawn before the copy.
            TimelineMessage.UNREADABLE
        }
}
