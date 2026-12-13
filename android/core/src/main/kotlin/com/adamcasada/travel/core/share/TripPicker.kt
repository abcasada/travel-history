package com.adamcasada.travel.core.share

import com.adamcasada.travel.core.api.ApiException
import com.adamcasada.travel.core.api.CompanionTrip
import java.time.LocalDate
import java.time.format.DateTimeParseException
import java.time.format.TextStyle
import java.util.Locale

/** One trip in the share screen's list: what the row shows. */
data class TripChoice(val id: Long, val title: String, val dates: String) {
    companion object {
        fun of(trip: CompanionTrip) = TripChoice(trip.id, trip.title.ifBlank { "Trip ${trip.id}" }, TripDates.label(trip.startDate, trip.endDate))
    }
}

/** Why the share screen shows the typed trip number instead of the list. */
enum class TypedReason {
    /** The token has no `trips_read` scope: paired before the trip list existed (D-390). */
    PAIRED_BEFORE_LIST,

    /** The account can't add photos to any trip yet. */
    NO_TRIPS,

    /** The list couldn't be loaded (offline, server trouble); the number still works. */
    UNAVAILABLE,

    /** The person chose to type a number (a trip past the list's 50). */
    CHOSEN,
}

/** How the share screen asks for the trip. */
sealed interface TripField {
    data object Loading : TripField

    /** Pick from [trips]; [selected] is the chosen trip's id, if any. */
    data class Choose(val trips: List<TripChoice>, val selected: Long?) : TripField

    /** Type the trip's number or paste its page address ([TripNumber]). */
    data class Typed(val reason: TypedReason) : TripField
}

/**
 * The trip picker's decisions (D-390), kept off the device so JVM tests check them: what to show
 * after asking the server for the list, and which trip to preselect.
 */
object TripPicker {
    /**
     * After `GET /companion/trips`: [trips], or the failure. [lastTrip] is the trip the previous
     * share went to; it is preselected when it is in the list, else the first trip when it is in
     * progress (the list puts those first). Otherwise nothing is chosen: photos never go to a
     * guessed trip.
     */
    fun afterLoad(result: Result<List<CompanionTrip>>, lastTrip: Long?, today: LocalDate): TripField {
        val trips = result.getOrElse { return TripField.Typed(reasonFor(it)) }
        if (trips.isEmpty()) return TripField.Typed(TypedReason.NO_TRIPS)
        val choices = trips.map(TripChoice::of)
        val selected = when {
            lastTrip != null && trips.any { it.id == lastTrip } -> lastTrip
            inProgress(trips.first(), today) -> trips.first().id
            else -> null
        }
        return TripField.Choose(choices, selected)
    }

    private fun reasonFor(error: Throwable): TypedReason =
        if (error is ApiException.Rejected && error.status == 403) TypedReason.PAIRED_BEFORE_LIST else TypedReason.UNAVAILABLE

    /** Within the trip's dates, give or take a day (its dates are local to wherever it was). */
    fun inProgress(trip: CompanionTrip, today: LocalDate): Boolean {
        val start = TripDates.parse(trip.startDate) ?: return false
        val end = TripDates.parse(trip.endDate) ?: return false
        return !start.isAfter(today.plusDays(1)) && !end.isBefore(today.minusDays(1))
    }
}

/** A trip's dates as the list shows them: "3–9 Mar 2026", "28 Feb – 3 Mar 2026", "4 Mar 2026". */
object TripDates {
    fun parse(text: String): LocalDate? = try {
        LocalDate.parse(text)
    } catch (_: DateTimeParseException) {
        null
    }

    fun label(startText: String, endText: String): String {
        val start = parse(startText) ?: return ""
        val end = parse(endText)?.takeIf { !it.isBefore(start) } ?: start
        return when {
            end == start -> full(start)
            end.year != start.year -> "${full(start)} – ${full(end)}"
            end.month != start.month -> "${start.dayOfMonth} ${month(start)} – ${full(end)}"
            else -> "${start.dayOfMonth}–${full(end)}"
        }
    }

    private fun month(date: LocalDate) = date.month.getDisplayName(TextStyle.SHORT, Locale.ENGLISH)

    private fun full(date: LocalDate) = "${date.dayOfMonth} ${month(date)} ${date.year}"
}
