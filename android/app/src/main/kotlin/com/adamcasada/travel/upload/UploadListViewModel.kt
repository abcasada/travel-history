package com.adamcasada.travel.upload

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.text.UploadRow
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** What the paired screen's upload list shows. */
data class UploadListState(
    val rows: List<UploadRow> = emptyList(),
    /** Some rows are finished (added) and can be cleared. */
    val canClear: Boolean = false,
)

/**
 * The upload list: the queue as rows, refreshed whenever the queue changes (including from the
 * running job), with Retry, Remove and Clear. Queue files are read on [io].
 */
class UploadListViewModel(
    private val manager: UploadManager,
    private val io: CoroutineDispatcher,
    /** Starts the runner after a retry (the app is on screen); called on [io]. */
    private val start: () -> Unit = {},
) : ViewModel() {
    private val _state = MutableStateFlow(UploadListState())
    val state: StateFlow<UploadListState> = _state.asStateFlow()
    private val stopListening = manager.queue.addListener { refresh() }

    init {
        refresh()
    }

    private fun refresh() {
        viewModelScope.launch {
            val items = withContext(io) { manager.queue.all() }
            _state.value = UploadListState(items.map(UploadRow::of), canClear = items.any { it.state == QueuedUpload.State.DONE })
        }
    }

    fun retry(localId: String) {
        viewModelScope.launch {
            withContext(io) { if (manager.retry(localId)) start() }
        }
    }

    fun remove(localId: String) {
        viewModelScope.launch { withContext(io) { manager.remove(localId) } }
    }

    fun clearDone() {
        viewModelScope.launch { withContext(io) { manager.clearDone() } }
    }

    override fun onCleared() = stopListening()
}
