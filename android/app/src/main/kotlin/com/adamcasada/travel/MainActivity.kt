package com.adamcasada.travel

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.adamcasada.travel.core.pairing.PairLink
import com.adamcasada.travel.pairing.PairingViewModel
import com.adamcasada.travel.ui.PairingActions
import com.adamcasada.travel.ui.PairingApp
import com.adamcasada.travel.ui.TravelTheme
import kotlinx.coroutines.Dispatchers

/** The only activity: pairing now; the upload queue and the share target join it in item 45. */
class MainActivity : ComponentActivity() {
    private val pairing: PairingViewModel by viewModels {
        viewModelFactory {
            initializer {
                val app = application as TravelApp
                PairingViewModel(
                    store = app.pairingStore,
                    checker = app.pairingChecker,
                    allowLanCleartext = BuildConfig.ALLOW_LAN_CLEARTEXT,
                    io = Dispatchers.IO,
                    onUnpaired = { app.secretBox.destroy() },
                )
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) handleLink(intent)
        val actions = PairingActions(
            offer = pairing::offer,
            confirm = pairing::confirmOffer,
            dismiss = pairing::dismissOffer,
            recheck = pairing::recheck,
            unpair = pairing::unpair,
        )
        setContent {
            TravelTheme {
                Surface {
                    val state by pairing.state.collectAsStateWithLifecycle()
                    Box(Modifier.windowInsetsPadding(WindowInsets.safeDrawing)) {
                        PairingApp(state, actions)
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleLink(intent)
    }

    /** An opened pairing link only offers the pairing; the person confirms it in a dialog. */
    private fun handleLink(intent: Intent?) {
        val data = intent?.data ?: return
        if (intent.action == Intent.ACTION_VIEW && data.scheme == PairLink.SCHEME) pairing.offer(data.toString())
    }
}
