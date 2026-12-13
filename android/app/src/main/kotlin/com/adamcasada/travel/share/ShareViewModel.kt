package com.adamcasada.travel.share

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.adamcasada.travel.core.pairing.RecordStore
import com.adamcasada.travel.core.queue.StagedFile
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.api.CompanionTrip
import com.adamcasada.travel.core.share.ShareRequest
import com.adamcasada.travel.core.share.TripField
import com.adamcasada.travel.core.share.TripNumber
import com.adamcasada.travel.core.share.TripPicker
import com.adamcasada.travel.core.share.TypedReason
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException
import java.io.InputStream
import java.time.LocalDate

/** Reads the files a share points at (the content resolver on the phone, a map in tests). */
interface SharedFiles {
    /** The file's name for notifications; never sent anywhere. */
    fun displayName(uri: String): String

    /** The bytes, or null when the grant is gone or the file can't be opened. */
    fun open(uri: String): InputStream?
}

enum class SharePhase { NONE, COPYING, READY }

/** The trips this phone's pairing may list (`GET /companion/trips`, blocking; throws `ApiException`). */
fun interface TripLister {
    fun trips(): List<CompanionTrip>
}

/** What the "add photos to a trip" screen shows. */
data class ShareUiState(
    val phase: SharePhase = SharePhase.NONE,
    val staged: List<StagedFile> = emptyList(),
    /** Photos in the share that couldn't be read or copied. */
    val unreadable: Int = 0,
    /** Items of the share that aren't photos, or came past the limit. */
    val skipped: Int = 0,
    /** The list of trips, or the typed number when the list isn't available (D-390). */
    val trip: TripField = TripField.Loading,
    val tripText: String = "",
    val tripInvalid: Boolean = false,
)

/**
 * "Share to Travel" (D-310): each shared photo is copied into the app's private outbox at once
 * (the share's read grant ends with it), then the person names the trip and the photos are
 * queued. The trip comes from the server's list (`trips_read`, D-390) while the copies are made;
 * a typed number or pasted trip page address stays as the fallback: for a pairing made before the
 * list existed, when the list can't be loaded, and for a trip past the list's 50.
 */
class ShareViewModel(
    private val manager: UploadManager,
    private val files: SharedFiles,
    private val lastTrip: RecordStore,
    private val io: CoroutineDispatcher,
    private val lister: TripLister,
    /** Starts the runner (the app is on screen); called on [io]. */
    private val start: () -> Unit = {},
    private val today: () -> LocalDate = { LocalDate.now() },
) : ViewModel() {
    private val _state = MutableStateFlow(ShareUiState())
    val state: StateFlow<ShareUiState> = _state.asStateFlow()

    private val _queued = Channel<Int>(Channel.BUFFERED)

    /** One value per batch added to the queue (its size): the screen then asks for notifications. */
    val queued = _queued.receiveAsFlow()

    /** A share arrived. A share already open is replaced and its copies deleted. */
    fun offer(request: ShareRequest) {
        viewModelScope.launch {
            withContext(io) { manager.discard(_state.value.staged) }
            val remembered = _state.value.tripText.ifBlank { withContext(io) { lastTrip.read().orEmpty() } }
            _state.value = ShareUiState(phase = SharePhase.COPYING, skipped = request.skipped, tripText = remembered)
            launch { loadTrips(TripNumber.parse(remembered)) }
            val staged = mutableListOf<StagedFile>()
            var unreadable = 0
            withContext(io) {
                for (item in request.items) {
                    try {
                        val input = files.open(item.uri)
                        if (input == null) {
                            unreadable++
                        } else {
                            input.use { staged += manager.stage(files.displayName(item.uri), it) }
                        }
                    } catch (_: IOException) {
                        unreadable++
                    } catch (_: SecurityException) {
                        unreadable++
                    }
                }
            }
            _state.update { it.copy(phase = SharePhase.READY, staged = staged, unreadable = unreadable) }
        }
    }

    private suspend fun loadTrips(lastTrip: Long?) {
        val result = withContext(io) { runCatching { lister.trips() } }
        val field = TripPicker.afterLoad(result, lastTrip, today())
        _state.update { if (it.phase == SharePhase.NONE) it else it.copy(trip = field) }
    }

    fun setTrip(text: String) = _state.update { it.copy(tripText = text, tripInvalid = false) }

    /** A trip picked from the list. */
    fun choose(tripId: Long) = _state.update { state ->
        val field = state.trip
        if (field is TripField.Choose && field.trips.any { it.id == tripId }) {
            state.copy(trip = field.copy(selected = tripId), tripInvalid = false)
        } else {
            state
        }
    }

    /** "Another trip": type its number instead (one past the list's 50). */
    fun typeNumber() = _state.update { it.copy(trip = TripField.Typed(TypedReason.CHOSEN), tripInvalid = false) }

    /** The person chose the trip: queue the copies and start sending. */
    fun confirm() {
        val current = _state.value
        if (current.phase != SharePhase.READY || current.staged.isEmpty()) return
        val field = current.trip
        val picked = (field as? TripField.Choose)?.let { f -> f.trips.firstOrNull { it.id == f.selected } }
        val tripId = when (field) {
            is TripField.Choose -> picked?.id
            is TripField.Typed -> TripNumber.parse(current.tripText)
            TripField.Loading -> return // the button waits for the list (or its fallback)
        }
        if (tripId == null) {
            _state.update { it.copy(tripInvalid = true) }
            return
        }
        viewModelScope.launch {
            withContext(io) {
                manager.enqueue(tripId, current.staged, picked?.title.orEmpty())
                lastTrip.write(tripId.toString())
                start()
            }
            _state.value = ShareUiState()
            _queued.send(current.staged.size)
        }
    }

    /** The person backed out: the copies are deleted. */
    fun cancel() {
        val staged = _state.value.staged
        _state.value = ShareUiState()
        viewModelScope.launch { withContext(io) { manager.discard(staged) } }
    }
}
