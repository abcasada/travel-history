package com.adamcasada.travel

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.pairing.PairLink
import com.adamcasada.travel.pairing.PairingViewModel
import com.adamcasada.travel.share.ContentSharedFiles
import com.adamcasada.travel.share.SharePhase
import com.adamcasada.travel.share.ShareViewModel
import com.adamcasada.travel.share.TripLister
import com.adamcasada.travel.ui.PairingActions
import com.adamcasada.travel.ui.PairingApp
import com.adamcasada.travel.ui.ShareActions
import com.adamcasada.travel.ui.SharePairFirst
import com.adamcasada.travel.ui.ShareScreen
import com.adamcasada.travel.ui.TravelTheme
import com.adamcasada.travel.ui.UploadActions
import com.adamcasada.travel.upload.UploadListViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * The only activity: pairing, the upload list, and the "Share to Travel" target for photos
 * (the share arrives as a new intent on this same activity).
 */
class MainActivity : ComponentActivity() {
    private val app get() = application as TravelApp

    private val pairing: PairingViewModel by viewModels {
        viewModelFactory {
            initializer {
                val app = application as TravelApp
                PairingViewModel(
                    store = app.pairingStore,
                    checker = app.pairingChecker,
                    allowLanCleartext = BuildConfig.ALLOW_LAN_CLEARTEXT,
                    io = Dispatchers.IO,
                    onPaired = {
                        // Uploads paused because the token was refused start afresh with the new one.
                        app.queue.resumeAfterPairing()
                        app.notifications.clearPaused()
                        app.scheduler.start()
                    },
                    onUnpaired = { app.secretBox.destroy() },
                )
            }
        }
    }

    private val uploads: UploadListViewModel by viewModels {
        viewModelFactory {
            initializer {
                val app = application as TravelApp
                UploadListViewModel(app.uploads, Dispatchers.IO, start = app.scheduler::start)
            }
        }
    }

    private val share: ShareViewModel by viewModels {
        viewModelFactory {
            initializer {
                val app = application as TravelApp
                val lister = TripLister {
                    app.pairingStore.load()?.let { UploadApi(it, app.httpClient).trips() } ?: emptyList()
                }
                ShareViewModel(
                    app.uploads,
                    ContentSharedFiles(app.contentResolver),
                    app.lastTrip,
                    Dispatchers.IO,
                    lister,
                    start = app.scheduler::start,
                )
            }
        }
    }

    private val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) handleIntent(intent)
        val pairingActions = PairingActions(
            offer = pairing::offer,
            confirm = pairing::confirmOffer,
            dismiss = pairing::dismissOffer,
            recheck = pairing::recheck,
            unpair = pairing::unpair,
        )
        val uploadActions = UploadActions(retry = uploads::retry, remove = uploads::remove, clear = uploads::clearDone)
        val shareActions = ShareActions(
            setTrip = share::setTrip,
            choose = share::choose,
            typeNumber = share::typeNumber,
            confirm = share::confirm,
            cancel = share::cancel,
        )
        // Asked when the first photo is queued, not at launch; uploads work without it.
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) { share.queued.collect { askForNotifications() } }
        }
        setContent {
            TravelTheme {
                Surface {
                    val pairingState by pairing.state.collectAsStateWithLifecycle()
                    val uploadState by uploads.state.collectAsStateWithLifecycle()
                    val shareState by share.state.collectAsStateWithLifecycle()
                    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
                        if (shareState.phase == SharePhase.NONE) {
                            PairingApp(pairingState, pairingActions, uploadState, uploadActions)
                        } else {
                            Column(
                                Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 24.dp),
                                verticalArrangement = Arrangement.spacedBy(16.dp),
                            ) {
                                when {
                                    pairingState.loading -> Unit
                                    pairingState.paired != null -> ShareScreen(shareState, shareActions)
                                    else -> SharePairFirst(onClose = share::cancel)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        // After a restart or a reboot: whatever is still waiting goes on (the app is on screen,
        // so a user-initiated job may be started).
        lifecycleScope.launch(Dispatchers.IO) { app.scheduler.start() }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        if (intent == null) return
        val data = intent.data
        if (intent.action == Intent.ACTION_VIEW && data != null && data.scheme == PairLink.SCHEME) {
            // An opened pairing link only offers the pairing; the person confirms it in a dialog.
            pairing.offer(data.toString())
            return
        }
        ContentSharedFiles(contentResolver).parse(intent)?.let(share::offer)
    }

    private fun askForNotifications() {
        if (Build.VERSION.SDK_INT < 33) return
        val granted = ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        if (!granted) notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
    }
}
