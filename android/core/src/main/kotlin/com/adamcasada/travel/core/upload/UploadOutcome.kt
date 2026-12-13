package com.adamcasada.travel.core.upload

/** How one upload attempt ended; the queue decides from this what happens next. */
sealed interface UploadOutcome {
    /**
     * The server made the photo ([mediaId]), or imported the file (the batch's id; [duplicate]:
     * it already had these bytes, D-100).
     */
    data class Done(val mediaId: Long?, val duplicate: Boolean = false) : UploadOutcome

    /** It will never succeed as it is; tell the person why ([reason], [detail]) and stop. */
    data class Failed(val reason: FailureReason, val detail: String) : UploadOutcome

    /** A passing problem (no network, server error, rate limit): try again after [afterSeconds]. */
    data class RetryLater(val afterSeconds: Long, val detail: String) : UploadOutcome

    /** Every byte arrived and the server is still processing; check again later. */
    data object StillProcessing : UploadOutcome

    /** The token was refused (401): nothing more can be sent until the device is paired again. */
    data object Unpaired : UploadOutcome

    /** The run was stopped (the system ended the job, or the person cancelled). */
    data object Cancelled : UploadOutcome
}

enum class FailureReason {
    /** 404 at start: the trip is gone or the account may no longer add photos to it. */
    TRIP_UNAVAILABLE,

    /** 409 at start: the trip's photo limit for this account. */
    LIMIT_REACHED,

    /** 413, 422 …: too large, empty, or refused as sent. */
    REJECTED,

    /** The server tried and couldn't make a photo of it (`failed` after completing). */
    PROCESSING_FAILED,

    /** Started over too often (the partial file kept going missing). */
    TOO_MANY_RESTARTS,

    /** The local copy is gone or unreadable. */
    FILE_MISSING,
}
