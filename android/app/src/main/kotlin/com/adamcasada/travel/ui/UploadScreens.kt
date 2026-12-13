package com.adamcasada.travel.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.adamcasada.travel.R
import com.adamcasada.travel.core.share.TripField
import com.adamcasada.travel.core.share.TypedReason
import com.adamcasada.travel.core.text.Sentences
import com.adamcasada.travel.core.text.UploadRow
import com.adamcasada.travel.share.SharePhase
import com.adamcasada.travel.share.ShareUiState
import com.adamcasada.travel.upload.UploadListState

data class UploadActions(val retry: (String) -> Unit, val remove: (String) -> Unit, val clear: () -> Unit)

data class ShareActions(
    val setTrip: (String) -> Unit,
    val choose: (Long) -> Unit,
    val typeNumber: () -> Unit,
    val confirm: () -> Unit,
    val cancel: () -> Unit,
)

/** The photos waiting, being sent, added or failed, on the paired screen. */
@Composable
fun UploadList(state: UploadListState, actions: UploadActions) {
    Text(
        stringResource(R.string.uploads_title),
        style = MaterialTheme.typography.titleLarge,
        modifier = Modifier.semantics { heading() },
    )
    if (state.rows.isEmpty()) {
        Text(stringResource(R.string.uploads_empty))
        return
    }
    state.rows.forEachIndexed { index, row ->
        if (index > 0) HorizontalDivider()
        UploadRowView(row, actions)
    }
    if (state.canClear) {
        OutlinedButton(onClick = actions.clear) { Text(stringResource(R.string.uploads_clear)) }
    }
}

@Composable
private fun UploadRowView(row: UploadRow, actions: UploadActions) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(row.title, style = MaterialTheme.typography.titleMedium)
        // Progress changes are not announced every few percent; state changes are.
        Text(
            row.status,
            color = if (row.failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
            modifier = if (row.progress == null) Modifier.semantics { liveRegion = LiveRegionMode.Polite } else Modifier,
        )
        row.progress?.let {
            LinearProgressIndicator(progress = { it / 100f }, modifier = Modifier.fillMaxWidth())
        }
        if (row.canRetry || row.canRemove) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (row.canRetry) {
                    val label = stringResource(R.string.upload_retry_description, row.title)
                    TextButton(onClick = { actions.retry(row.localId) }, modifier = Modifier.semantics { contentDescription = label }) {
                        Text(stringResource(R.string.upload_retry))
                    }
                }
                if (row.canRemove) {
                    val label = stringResource(R.string.upload_remove_description, row.title)
                    TextButton(onClick = { actions.remove(row.localId) }, modifier = Modifier.semantics { contentDescription = label }) {
                        Text(stringResource(R.string.upload_remove))
                    }
                }
            }
        }
    }
}

/** "Share to Travel": the trip, then add. */
@Composable
fun ShareScreen(state: ShareUiState, actions: ShareActions) {
    Text(
        stringResource(R.string.share_title),
        style = MaterialTheme.typography.headlineSmall,
        modifier = Modifier.semantics { heading() },
    )
    when (state.phase) {
        SharePhase.NONE -> Unit
        SharePhase.COPYING -> {
            CircularProgressIndicator()
            Text(stringResource(R.string.share_copying), modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
        }
        SharePhase.READY -> ShareReady(state, actions)
    }
}

@Composable
private fun ShareReady(state: ShareUiState, actions: ShareActions) {
    val count = state.staged.size
    if (count == 0) {
        Text(stringResource(R.string.share_nothing), color = MaterialTheme.colorScheme.error)
        OutlinedButton(onClick = actions.cancel) { Text(stringResource(R.string.close)) }
        return
    }
    Text(stringResource(R.string.share_ready, Sentences.photos(count)))
    if (state.unreadable > 0) {
        Text(stringResource(R.string.share_unreadable, Sentences.photos(state.unreadable)), color = MaterialTheme.colorScheme.error)
    }
    if (state.skipped > 0) Text(stringResource(R.string.share_skipped, state.skipped))
    when (val field = state.trip) {
        TripField.Loading -> Text(
            stringResource(R.string.share_trips_loading),
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        )
        is TripField.Choose -> TripList(field, state.tripInvalid, actions)
        is TripField.Typed -> TypedTrip(state, field.reason, actions)
    }
    Button(
        onClick = actions.confirm,
        enabled = state.trip != TripField.Loading,
        modifier = Modifier.fillMaxWidth(),
    ) { Text(stringResource(R.string.share_add)) }
    OutlinedButton(onClick = actions.cancel) { Text(stringResource(R.string.cancel)) }
}

/** The trips this account may add photos to, one to choose (radio buttons, D-390). */
@Composable
private fun TripList(field: TripField.Choose, invalid: Boolean, actions: ShareActions) {
    Text(stringResource(R.string.share_trips_label), style = MaterialTheme.typography.titleSmall)
    if (invalid) Text(stringResource(R.string.share_trips_choose), color = MaterialTheme.colorScheme.error)
    Column(Modifier.selectableGroup()) {
        field.trips.forEach { trip ->
            val selected = trip.id == field.selected
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp)
                    .selectable(selected = selected, role = Role.RadioButton, onClick = { actions.choose(trip.id) }),
            ) {
                RadioButton(selected = selected, onClick = null)
                Column(Modifier.padding(start = 8.dp)) {
                    Text(trip.title)
                    if (trip.dates.isNotEmpty()) {
                        Text(trip.dates, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
    TextButton(onClick = actions.typeNumber) { Text(stringResource(R.string.share_trips_other)) }
}

/** The fallback: a typed trip number or pasted trip page address, with why the list isn't here. */
@Composable
private fun TypedTrip(state: ShareUiState, reason: TypedReason, actions: ShareActions) {
    val why = when (reason) {
        TypedReason.PAIRED_BEFORE_LIST -> R.string.share_trips_paired_before
        TypedReason.NO_TRIPS -> R.string.share_trips_none
        TypedReason.UNAVAILABLE -> R.string.share_trips_unavailable
        TypedReason.CHOSEN -> null
    }
    if (why != null) Text(stringResource(why))
    OutlinedTextField(
        value = state.tripText,
        onValueChange = actions.setTrip,
        label = { Text(stringResource(R.string.share_trip_label)) },
        supportingText = {
            Text(stringResource(if (state.tripInvalid) R.string.share_trip_invalid else R.string.share_trip_help))
        },
        isError = state.tripInvalid,
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
        modifier = Modifier.fillMaxWidth().padding(top = 4.dp),
    )
}

/** A share arrived before this phone was paired. */
@Composable
fun SharePairFirst(onClose: () -> Unit) {
    Text(
        stringResource(R.string.share_title),
        style = MaterialTheme.typography.headlineSmall,
        modifier = Modifier.semantics { heading() },
    )
    Text(stringResource(R.string.share_pair_first))
    OutlinedButton(onClick = onClose) { Text(stringResource(R.string.close)) }
}
