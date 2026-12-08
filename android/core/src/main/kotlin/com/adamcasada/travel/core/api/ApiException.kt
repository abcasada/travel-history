package com.adamcasada.travel.core.api

import java.io.IOException

/**
 * What went wrong with one request, sorted by what the caller should do about it
 * (docs/companion-upload.md "Retries" and "Errors"). Messages carry the server's `detail`
 * sentence or the HTTP status, never a header, so never the token.
 */
sealed class ApiException(message: String, cause: Throwable? = null) : Exception(message, cause) {
    /** 401: the token is unknown, revoked, or its account can't upload any more. Re-pair. */
    class Unauthorized(detail: String) : ApiException(detail)

    /** 404: a trip the token can't add photos to, or an upload that isn't this token's. */
    class NotFound(detail: String) : ApiException(detail)

    /** 409: a wrong chunk index, completing too early, or the trip's photo limit. */
    class Conflict(detail: String) : ApiException(detail)

    /** 410: the server lost the partial file; start a new upload. */
    class Gone(detail: String) : ApiException(detail)

    /** 429: wait [retryAfterSeconds], then repeat the same request. */
    class RateLimited(val retryAfterSeconds: Long) : ApiException("rate limited for $retryAfterSeconds s")

    /** Another 4xx (411, 413, 422 …): this request will never succeed as it is. */
    class Rejected(val status: Int, detail: String) : ApiException("$status: $detail")

    /** 5xx: retry later with backoff. */
    class ServerError(val status: Int) : ApiException("server error $status")

    /** No answer: DNS, connection, TLS or timeout. Retry later with backoff. */
    class Network(cause: IOException) : ApiException(cause.javaClass.simpleName, cause)

    /** A 2xx whose body isn't what the API documents (a different server behind the address?). */
    class BadResponse(detail: String) : ApiException(detail)
}
