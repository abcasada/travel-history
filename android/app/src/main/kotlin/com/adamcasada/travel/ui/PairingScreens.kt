package com.adamcasada.travel.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import com.adamcasada.travel.R
import com.adamcasada.travel.core.pairing.PairLinkException.Reason
import com.adamcasada.travel.imports.TimelineAccess
import com.adamcasada.travel.imports.TimelineMessage
import com.adamcasada.travel.imports.TimelineUiState
import com.adamcasada.travel.pairing.PairingCheck
import com.adamcasada.travel.pairing.PairingUiState
import com.adamcasada.travel.upload.UploadListState

/** Callbacks the pairing screens send to the view model. */
data class PairingActions(
    val offer: (String) -> Unit,
    val confirm: () -> Unit,
    val dismiss: () -> Unit,
    val recheck: () -> Unit,
    val unpair: () -> Unit,
)

/** "Upload a Timeline export" (D-430): open the system file picker; hide the last message. */
data class TimelineActions(val pick: () -> Unit, val dismiss: () -> Unit)

@Composable
fun PairingApp(
    state: PairingUiState,
    actions: PairingActions,
    uploads: UploadListState,
    uploadActions: UploadActions,
    timeline: TimelineUiState,
    timelineActions: TimelineActions,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        val paired = state.paired
        when {
            state.loading -> CircularProgressIndicator()
            paired != null -> {
                PairedContent(paired.server, paired.host, paired.tokenPrefix, state.check, actions, uploads, uploadActions)
                TimelineSection(timeline, timelineActions)
                PairedFooter(paired.server, actions)
            }
            else -> NotPairedContent(state.linkError, actions)
        }
    }
    state.offered?.let { offered ->
        AlertDialog(
            onDismissRequest = actions.dismiss,
            title = { Text(stringResource(R.string.confirm_title)) },
            text = {
                Text(
                    if (state.paired != null) {
                        stringResource(R.string.confirm_replace, offered.host, state.paired.host)
                    } else {
                        stringResource(R.string.confirm_body, offered.host)
                    },
                )
            },
            confirmButton = { TextButton(onClick = actions.confirm) { Text(stringResource(R.string.confirm_pair)) } },
            dismissButton = { TextButton(onClick = actions.dismiss) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

@Composable
private fun NotPairedContent(error: Reason?, actions: PairingActions) {
    val context = LocalContext.current
    var scanning by rememberSaveable { mutableStateOf(false) }
    var cameraRefused by rememberSaveable { mutableStateOf(false) }
    var link by rememberSaveable { mutableStateOf("") }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        scanning = granted
        cameraRefused = !granted
    }

    Text(
        stringResource(R.string.pair_title),
        style = MaterialTheme.typography.headlineSmall,
        modifier = Modifier.semantics { heading() },
    )
    Text(stringResource(R.string.pair_intro))

    if (scanning) {
        QrScanner(
            onCode = {
                scanning = false
                actions.offer(it)
            },
            modifier = Modifier.fillMaxWidth().aspectRatio(1f),
        )
        OutlinedButton(onClick = { scanning = false }) { Text(stringResource(R.string.scan_stop)) }
    } else {
        Button(
            onClick = {
                val granted = ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) ==
                    PackageManager.PERMISSION_GRANTED
                if (granted) scanning = true else permission.launch(Manifest.permission.CAMERA)
            },
            modifier = Modifier.fillMaxWidth(),
        ) { Text(stringResource(R.string.scan_start)) }
    }
    if (cameraRefused) Text(stringResource(R.string.camera_refused), color = MaterialTheme.colorScheme.error)

    OutlinedTextField(
        value = link,
        onValueChange = { link = it },
        label = { Text(stringResource(R.string.paste_label)) },
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
        isError = error != null,
        modifier = Modifier.fillMaxWidth(),
    )
    OutlinedButton(onClick = { actions.offer(link) }, enabled = link.isNotBlank()) {
        Text(stringResource(R.string.paste_pair))
    }
    if (error != null) {
        Text(
            stringResource(errorText(error)),
            color = MaterialTheme.colorScheme.error,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        )
    }
}

@Composable
private fun PairedContent(
    server: String,
    host: String,
    tokenPrefix: String,
    check: PairingCheck,
    actions: PairingActions,
    uploads: UploadListState,
    uploadActions: UploadActions,
) {
    Text(
        stringResource(R.string.paired_title),
        style = MaterialTheme.typography.headlineSmall,
        modifier = Modifier.semantics { heading() },
    )
    Text(stringResource(R.string.paired_body, host, tokenPrefix))
    Text(
        stringResource(checkText(check)),
        color = if (check == PairingCheck.OK || check == PairingCheck.CHECKING) {
            MaterialTheme.colorScheme.onSurface
        } else {
            MaterialTheme.colorScheme.error
        },
        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
    )
    if (check == PairingCheck.UNREACHABLE) {
        OutlinedButton(onClick = actions.recheck) { Text(stringResource(R.string.check_again)) }
    }
    UploadList(uploads, uploadActions)
}

@Composable
private fun PairedFooter(server: String, actions: PairingActions) {
    val context = LocalContext.current
    OutlinedButton(onClick = {
        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("$server/app/")))
    }) { Text(stringResource(R.string.open_app)) }
    OutlinedButton(onClick = actions.unpair) { Text(stringResource(R.string.unpair)) }
}

/**
 * Timeline exports (D-430): offered only when the server says this pairing may upload them;
 * a pairing without them gets one sentence on how to add them.
 */
@Composable
private fun TimelineSection(state: TimelineUiState, actions: TimelineActions) {
    when (state.access) {
        TimelineAccess.UNKNOWN -> return
        TimelineAccess.NOT_ALLOWED -> {
            Text(stringResource(R.string.timeline_not_allowed))
            return
        }
        TimelineAccess.ALLOWED -> Unit
    }
    Text(
        stringResource(R.string.timeline_title),
        style = MaterialTheme.typography.titleLarge,
        modifier = Modifier.semantics { heading() },
    )
    Text(stringResource(R.string.timeline_intro))
    if (state.copying) {
        CircularProgressIndicator()
        Text(stringResource(R.string.timeline_copying), modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
    } else {
        Button(onClick = actions.pick, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.timeline_pick)) }
    }
    state.message?.let { message ->
        Text(
            stringResource(timelineText(message)),
            color = if (message == TimelineMessage.QUEUED) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.error,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        )
        TextButton(onClick = actions.dismiss) { Text(stringResource(R.string.close)) }
    }
}

private fun timelineText(message: TimelineMessage) = when (message) {
    TimelineMessage.QUEUED -> R.string.timeline_queued
    TimelineMessage.NOT_JSON -> R.string.timeline_not_json
    TimelineMessage.TOO_LARGE -> R.string.timeline_too_large
    TimelineMessage.UNREADABLE -> R.string.timeline_unreadable
}

private fun errorText(reason: Reason) = when (reason) {
    Reason.NOT_A_PAIR_LINK -> R.string.error_not_pair_link
    Reason.BAD_SERVER -> R.string.error_bad_server
    Reason.CLEARTEXT -> R.string.error_cleartext
    Reason.BAD_TOKEN -> R.string.error_bad_token
}

private fun checkText(check: PairingCheck) = when (check) {
    PairingCheck.CHECKING -> R.string.check_checking
    PairingCheck.OK -> R.string.check_ok
    PairingCheck.REFUSED -> R.string.check_refused
    PairingCheck.UNREACHABLE -> R.string.check_unreachable
}
