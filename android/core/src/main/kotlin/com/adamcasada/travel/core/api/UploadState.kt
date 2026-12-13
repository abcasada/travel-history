package com.adamcasada.travel.core.api

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** A photo upload as the server reports it (`PhotoUploadOut`, docs/companion-upload.md). */
@Serializable
data class UploadState(
    val id: String,
    @SerialName("trip_id") val tripId: Long,
    @SerialName("total_size") val totalSize: Long,
    @SerialName("chunk_size") val chunkSize: Long,
    @SerialName("received_bytes") val receivedBytes: Long,
    @SerialName("next_index") val nextIndex: Int,
    val status: String,
    val error: String = "",
    @SerialName("media_id") val mediaId: Long? = null,
) {
    companion object {
        const val OPEN = "open"
        const val PROCESSING = "processing"
        const val DONE = "done"
        const val FAILED = "failed"
        const val ABORTED = "aborted"

        /** Only for imports ([com.adamcasada.travel.core.upload.ImportTarget]): the server already had these bytes. */
        const val DUPLICATE = "duplicate"
    }
}
