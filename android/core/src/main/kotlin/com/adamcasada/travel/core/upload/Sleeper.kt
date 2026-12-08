package com.adamcasada.travel.core.upload

/** Waiting between retries and polls; tests pass a fake that only records the waits. */
fun interface Sleeper {
    fun sleep(millis: Long)

    companion object {
        val REAL = Sleeper { Thread.sleep(it) }
    }
}

/**
 * Retry timing (docs/design/android-patterns.md "Retries"). In-run retries are few and short;
 * longer waits go back to the scheduler (the job's own backoff), so a phone that lost its
 * network isn't kept awake.
 */
data class RetryPolicy(
    /** Transient failures in a row before giving the job back to the scheduler. */
    val maxAttempts: Int = 4,
    /** First in-run wait, doubled each time (1 s, 2 s, 4 s). */
    val baseDelayMillis: Long = 1_000,
    /** A 429's Retry-After up to this is waited out in the run; longer goes back to the scheduler. */
    val maxInRunWaitSeconds: Long = 60,
    /** What [UploadOutcome.RetryLater] asks for after a network or server error. */
    val laterSeconds: Long = 60,
    /** Starting a new upload after the server lost or expired the old one, at most this often. */
    val maxRestarts: Int = 2,
    /** Polling after complete: first wait, the cap each doubling stops at, and the total. */
    val pollFirstMillis: Long = 1_000,
    val pollMaxMillis: Long = 8_000,
    val pollTotalMillis: Long = 120_000,
)
