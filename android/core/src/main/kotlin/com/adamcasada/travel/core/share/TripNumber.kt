package com.adamcasada.travel.core.share

/**
 * The trip picker until the server can list trips for the companion (`trips_read` scope, D-310
 * (7)): the person types the trip's number, which ends the trip page's address
 * (`https://host/app/trips/12`), or pastes that address.
 */
object TripNumber {
    private val PLAIN = Regex("#?\\s*(\\d{1,12})\\s*")
    private val ADDRESS = Regex("/trips/(\\d{1,12})(?:[/?#]|$)")

    /** The trip id in [text], or null when it isn't a trip number or a trip page address. */
    fun parse(text: String): Long? {
        val trimmed = text.trim()
        val id = PLAIN.matchEntire(trimmed)?.groupValues?.get(1)
            ?: ADDRESS.find(trimmed)?.groupValues?.get(1)
            ?: return null
        return id.toLongOrNull()?.takeIf { it > 0 }
    }
}
