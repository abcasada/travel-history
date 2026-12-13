package com.adamcasada.travel

import android.app.Application
import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.api.userAgent
import com.adamcasada.travel.core.pairing.PairingStore
import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.UploadEngine
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.pairing.ServerPairingChecker
import com.adamcasada.travel.platform.AtomicFileQueueStore
import com.adamcasada.travel.platform.KeystoreSecretBox
import com.adamcasada.travel.platform.PrefsRecordStore
import com.adamcasada.travel.upload.UploadNotifications
import com.adamcasada.travel.upload.UploadRun
import com.adamcasada.travel.upload.UploadScheduler
import okhttp3.OkHttpClient
import java.io.File

/**
 * The app's few long-lived objects, made by hand (no DI framework: the graph is small;
 * docs/design/android-patterns.md "Structure").
 */
class TravelApp : Application() {
    val httpClient: OkHttpClient by lazy { UploadApi.client(userAgent(BuildConfig.VERSION_NAME)) }

    val secretBox by lazy { KeystoreSecretBox() }

    val pairingStore: PairingStore by lazy { PairingStore(PrefsRecordStore(this, "pairing"), secretBox) }

    val pairingChecker by lazy { ServerPairingChecker(httpClient) }

    val queue: UploadQueue by lazy { UploadQueue(AtomicFileQueueStore(File(filesDir, "queue.json"))) }

    val uploads: UploadManager by lazy { UploadManager(queue, FileOutbox(File(filesDir, "outbox"))) }

    val notifications by lazy { UploadNotifications(this) }

    val scheduler by lazy { UploadScheduler(this, queue) }

    val uploadRun by lazy {
        UploadRun(
            engine = UploadEngine(uploads, apiFor = { UploadApi(it, httpClient) }),
            queue = queue,
            pairings = pairingStore,
            notifications = notifications,
        )
    }

    /** The last trip a share went to, offered again next time. */
    val lastTrip by lazy { PrefsRecordStore(this, "last_trip") }

    override fun onCreate() {
        super.onCreate()
        notifications.createChannels()
        // Delete outbox copies no queue item names (a share that was never finished), and old rows.
        Thread({ uploads.sweep() }, "outbox-sweep").start()
    }
}
