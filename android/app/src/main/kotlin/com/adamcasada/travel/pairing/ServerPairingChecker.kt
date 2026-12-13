package com.adamcasada.travel.pairing

import com.adamcasada.travel.core.api.ApiException
import com.adamcasada.travel.core.api.UploadApi
import com.adamcasada.travel.core.pairing.Pairing
import okhttp3.OkHttpClient

/**
 * Asks the server whether it still accepts the token (`GET /companion/session`, D-390; blocking,
 * the view model calls it off the main thread).
 */
class ServerPairingChecker(private val client: OkHttpClient) : PairingChecker {
    override fun check(pairing: Pairing): PairingCheck =
        try {
            UploadApi(pairing, client).session()
            PairingCheck.OK
        } catch (_: ApiException.Unauthorized) {
            PairingCheck.REFUSED
        } catch (_: ApiException) {
            PairingCheck.UNREACHABLE
        }
}
