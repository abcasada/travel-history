package com.adamcasada.travel.core.api

import com.adamcasada.travel.core.pairing.Pairing
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * The photo-upload endpoints an upload token may call (docs/companion-upload.md), one blocking
 * call per method; run them off the main thread. Every failure is an [ApiException].
 *
 * What goes over the wire: the token (header), the trip id, the file's size, each chunk's bytes
 * and its SHA-256. No file name, no device details, nothing else (D-310).
 */
class UploadApi(private val pairing: Pairing, private val client: OkHttpClient) {
    private val base: HttpUrl = pairing.apiBase.toHttpUrl()

    fun start(tripId: Long, size: Long): UploadState =
        call(201, post("trips/$tripId/photos/uploads", """{"size":$size}""".toRequestBody(JSON_TYPE)))

    fun get(uploadId: String): UploadState = call(200, request("photos/uploads/$uploadId").get().build())

    fun putChunk(uploadId: String, index: Int, body: RequestBody, sha256Hex: String): UploadState =
        call(
            200,
            request("photos/uploads/$uploadId/chunks/$index")
                .header("X-Chunk-SHA256", sha256Hex)
                .put(body)
                .build(),
        )

    fun complete(uploadId: String): UploadState = call(202, post("photos/uploads/$uploadId/complete", EMPTY))

    fun abort(uploadId: String) {
        execute(request("photos/uploads/$uploadId").delete().build(), 204) { }
    }

    /**
     * Checks the pairing without changing anything: asks for an upload that can't exist. A live
     * token gets 404 (`{"detail": …}`), a revoked or unknown one 401 ([ApiException.Unauthorized]).
     * Interim, until the server has an endpoint that says who the token is (NEXT-44.md).
     */
    fun checkToken() {
        try {
            get(NIL_UUID)
            throw ApiException.BadResponse("the server answered for an upload that can't exist")
        } catch (e: ApiException.NotFound) {
            // The expected answer: the token was accepted and the upload isn't its own.
        }
    }

    private fun request(path: String): Request.Builder =
        Request.Builder()
            .url(base.resolve(path) ?: throw IllegalArgumentException("bad path"))
            .header("Authorization", "Bearer ${pairing.token}")
            .header("Accept", "application/json")

    private fun post(path: String, body: RequestBody) = request(path).post(body).build()

    private fun call(expected: Int, request: Request): UploadState =
        execute(request, expected) { response ->
            val text = response.body.string()
            try {
                JSON.decodeFromString(UploadState.serializer(), text)
            } catch (e: SerializationException) {
                throw ApiException.BadResponse("unexpected answer: ${e.message?.take(120)}")
            } catch (e: IllegalArgumentException) {
                throw ApiException.BadResponse("unexpected answer: ${e.message?.take(120)}")
            }
        }

    private fun <T> execute(request: Request, expected: Int, read: (Response) -> T): T {
        val response = try {
            client.newCall(request).execute()
        } catch (e: IOException) {
            throw ApiException.Network(e)
        }
        response.use {
            if (it.code == expected) {
                return try {
                    read(it)
                } catch (e: IOException) {
                    throw ApiException.Network(e)
                }
            }
            throw errorFor(it)
        }
    }

    private fun errorFor(response: Response): ApiException {
        val detail = detailOf(response)
        return when (val code = response.code) {
            401 -> ApiException.Unauthorized(detail)
            404 -> ApiException.NotFound(detail)
            409 -> ApiException.Conflict(detail)
            410 -> ApiException.Gone(detail)
            429 -> ApiException.RateLimited(retryAfter(response))
            in 500..599 -> ApiException.ServerError(code)
            in 200..299 -> ApiException.BadResponse("unexpected status $code")
            else -> ApiException.Rejected(code, detail)
        }
    }

    private fun detailOf(response: Response): String {
        val text = try {
            response.body.string().take(MAX_DETAIL_BODY)
        } catch (_: IOException) {
            return "HTTP ${response.code}"
        }
        return try {
            JSON.parseToJsonElement(text).jsonObject["detail"]?.jsonPrimitive?.content?.take(200)
        } catch (_: Exception) {
            null
        } ?: "HTTP ${response.code}"
    }

    private fun retryAfter(response: Response): Long =
        response.header("Retry-After")?.trim()?.toLongOrNull()?.coerceIn(1, MAX_RETRY_AFTER) ?: DEFAULT_RETRY_AFTER

    companion object {
        const val NIL_UUID = "00000000-0000-0000-0000-000000000000"
        private const val MAX_DETAIL_BODY = 4096
        private const val DEFAULT_RETRY_AFTER = 30L
        private const val MAX_RETRY_AFTER = 3600L
        private val JSON_TYPE = "application/json".toMediaType()
        private val EMPTY = ByteArray(0).toRequestBody(null)
        internal val JSON = Json { ignoreUnknownKeys = true }

        /**
         * The client for the companion's requests: no cookies (the default), no cache, the
         * app's own User-Agent and nothing else about the device, timeouts sized for 32 MiB
         * chunks on a slow uplink.
         */
        fun client(userAgent: String): OkHttpClient =
            OkHttpClient.Builder()
                .connectTimeout(20, TimeUnit.SECONDS)
                .writeTimeout(120, TimeUnit.SECONDS)
                .readTimeout(60, TimeUnit.SECONDS)
                .addInterceptor { chain ->
                    chain.proceed(chain.request().newBuilder().header("User-Agent", userAgent).build())
                }
                .build()
    }
}
