package com.adamcasada.travel.core.api

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * What a token with the `imports` scope may send (`import_limits` of `GET /companion/session`,
 * D-430): one file's size limit, the chunk size, and the import kinds.
 */
@Serializable
data class ImportLimits(
    @SerialName("max_bytes") val maxBytes: Long,
    @SerialName("chunk_bytes") val chunkBytes: Long,
    val kinds: List<String> = emptyList(),
)

/** An import upload as the server reports it (`UploadOut`, `POST /uploads`). */
@Serializable
data class ImportUploadState(
    val id: String,
    val kind: String,
    @SerialName("total_size") val totalSize: Long,
    @SerialName("chunk_size") val chunkSize: Long,
    @SerialName("received_bytes") val receivedBytes: Long,
    @SerialName("next_index") val nextIndex: Int,
    /** `open`, `complete` or `aborted`. */
    val status: String,
    @SerialName("import_batch_id") val importBatchId: Long? = null,
)

/**
 * The import its completion made (`ImportBatchOut`, `GET /imports/{id}`): the token reads only
 * the status, the error and the summary's counts, never the archived file.
 */
@Serializable
data class ImportBatchState(
    val id: Long,
    val kind: String,
    /** queued, processing, done, duplicate, failed, unsupported (preview and discarded don't occur here). */
    val status: String,
    val error: String = "",
)
