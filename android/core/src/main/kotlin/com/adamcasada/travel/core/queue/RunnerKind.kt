package com.adamcasada.travel.core.queue

/** Which Android mechanism runs the queue (D-310 (6)); both call [UploadEngine.runOnce]. */
enum class RunnerKind {
    /** Android 14+ (API 34): a user-initiated data transfer job, no fixed runtime limit. */
    USER_INITIATED_JOB,

    /** Android 8–13: expedited WorkManager work, a `dataSync` foreground service before Android 12. */
    EXPEDITED_WORK,
    ;

    companion object {
        fun forSdk(sdk: Int) = if (sdk >= 34) USER_INITIATED_JOB else EXPEDITED_WORK
    }
}
