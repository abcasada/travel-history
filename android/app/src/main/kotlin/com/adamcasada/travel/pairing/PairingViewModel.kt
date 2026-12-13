package com.adamcasada.travel.pairing

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.adamcasada.travel.core.pairing.PairLink
import com.adamcasada.travel.core.pairing.PairLinkException
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.pairing.PairingStore
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

enum class PairingCheck { CHECKING, OK, REFUSED, UNREACHABLE }

fun interface PairingChecker {
    fun check(pairing: Pairing): PairingCheck
}

/** What the pairing screens show. One immutable value; the screen only renders it. */
data class PairingUiState(
    val loading: Boolean = true,
    val paired: Pairing? = null,
    val check: PairingCheck = PairingCheck.CHECKING,
    /** A link waiting for the person to confirm it (always asked: links can come from any page). */
    val offered: Pairing? = null,
    /** Why the last pasted, scanned or opened link was refused. */
    val linkError: PairLinkException.Reason? = null,
)

/**
 * Pairing with an upload token (D-290, D-310): parse a pasted, scanned or opened link, confirm
 * it, store it sealed by the Keystore, then ask the server whether it accepts the token. Every
 * blocking call runs on [io].
 */
class PairingViewModel(
    private val store: PairingStore,
    private val checker: PairingChecker,
    private val allowLanCleartext: Boolean,
    private val io: CoroutineDispatcher,
    /** Called on [io] after a new pairing is saved (resumes uploads paused for pairing). */
    private val onPaired: () -> Unit = {},
    /** Called after unpairing (forgets the Keystore key). */
    private val onUnpaired: () -> Unit = {},
) : ViewModel() {
    private val _state = MutableStateFlow(PairingUiState())
    val state: StateFlow<PairingUiState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            val pairing = withContext(io) { store.load() }
            _state.value = PairingUiState(loading = false, paired = pairing)
            if (pairing != null) check(pairing)
        }
    }

    /** A link from the paste field, the scanner or an opened `com.adamcasada.travel:/pair` link. */
    fun offer(text: String) {
        try {
            val pairing = PairLink.parse(text, allowLanCleartext)
            _state.update { it.copy(offered = pairing, linkError = null) }
        } catch (e: PairLinkException) {
            _state.update { it.copy(offered = null, linkError = e.reason) }
        }
    }

    fun dismissOffer() = _state.update { it.copy(offered = null) }

    fun confirmOffer() {
        val pairing = _state.value.offered ?: return
        viewModelScope.launch {
            withContext(io) { store.save(pairing) }
            _state.update { it.copy(paired = pairing, offered = null, linkError = null) }
            withContext(io) { onPaired() }
            check(pairing)
        }
    }

    fun recheck() {
        _state.value.paired?.let { viewModelScope.launch { check(it) } }
    }

    fun unpair() {
        viewModelScope.launch {
            withContext(io) {
                store.clear()
                onUnpaired()
            }
            _state.update { PairingUiState(loading = false) }
        }
    }

    private suspend fun check(pairing: Pairing) {
        _state.update { it.copy(check = PairingCheck.CHECKING) }
        val result = withContext(io) { checker.check(pairing) }
        // Only if it's still the same pairing (unpaired or replaced meanwhile: drop it).
        _state.update { if (it.paired == pairing) it.copy(check = result) else it }
    }
}
