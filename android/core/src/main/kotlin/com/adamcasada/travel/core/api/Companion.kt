package com.adamcasada.travel.core.api

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** What the server says about this phone's token (`GET /companion/session`, D-390). */
@Serializable
data class CompanionSession(
    @SerialName("token_prefix") val tokenPrefix: String,
    val name: String,
    val scopes: List<String>,
    @SerialName("photo_limits") val photoLimits: PhotoLimits,
    /** Only with the `imports` scope, asked for when the device was added (D-430). */
    @SerialName("import_limits") val importLimits: ImportLimits? = null,
) {
    /** Paired after the trip list existed: the share screen offers trips by name. */
    val canListTrips: Boolean get() = TRIPS_READ in scopes

    /** Allowed to upload Timeline exports: the paired screen offers it. */
    val canImportTimeline: Boolean
        get() = IMPORTS in scopes && importLimits?.kinds?.contains(GOOGLE_TIMELINE) == true

    companion object {
        const val TRIPS_READ = "trips_read"
        const val IMPORTS = "imports"
        const val GOOGLE_TIMELINE = "google_timeline"
    }
}

@Serializable
data class PhotoLimits(
    @SerialName("max_bytes") val maxBytes: Long,
    @SerialName("chunk_bytes") val chunkBytes: Long,
    @SerialName("max_pixels") val maxPixels: Long,
    val formats: List<String> = emptyList(),
)

/**
 * One trip the account may add photos to (`GET /companion/trips`): id, title and dates only.
 * Dates are ISO `yyyy-mm-dd`, the trip's own local dates.
 */
@Serializable
data class CompanionTrip(
    val id: Long,
    val title: String,
    @SerialName("start_date") val startDate: String,
    @SerialName("end_date") val endDate: String,
)
