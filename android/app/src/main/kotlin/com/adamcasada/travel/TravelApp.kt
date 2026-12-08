package com.adamcasada.travel

import android.app.Application
import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.userAgent
import com.adamcasada.travel.core.pairing.PairingStore
import com.adamcasada.travel.pairing.ServerPairingChecker
import com.adamcasada.travel.platform.KeystoreSecretBox
import com.adamcasada.travel.platform.PrefsRecordStore
import okhttp3.OkHttpClient

/**
 * The app's few long-lived objects, made by hand (no DI framework: the graph is small;
 * docs/design/android-patterns.md "Structure").
 */
class TravelApp : Application() {
    val httpClient: OkHttpClient by lazy { UploadApi.client(userAgent(BuildConfig.VERSION_NAME)) }

    val secretBox by lazy { KeystoreSecretBox() }

    val pairingStore: PairingStore by lazy { PairingStore(PrefsRecordStore(this, "pairing"), secretBox) }

    val pairingChecker by lazy { ServerPairingChecker(httpClient) }
}
