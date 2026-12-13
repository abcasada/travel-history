package com.adamcasada.travel.core

import com.adamcasada.travel.core.share.TripNumber
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class TripNumberTest {
    @Test
    fun `a plain number, with a hash or spaces`() {
        assertEquals(12L, TripNumber.parse("12"))
        assertEquals(12L, TripNumber.parse("  #12 "))
        assertEquals(4096L, TripNumber.parse("4096"))
    }

    @Test
    fun `the trip page's address, however it ends`() {
        assertEquals(12L, TripNumber.parse("https://travel.example.org/app/trips/12"))
        assertEquals(12L, TripNumber.parse("http://192.168.1.5:5173/app/trips/12/"))
        assertEquals(12L, TripNumber.parse("https://travel.example.org/app/trips/12/edit"))
        assertEquals(12L, TripNumber.parse("https://travel.example.org/app/trips/12?tab=photos"))
        assertEquals(12L, TripNumber.parse("https://travel.example.org/app/trips/12#photos"))
        assertEquals(7L, TripNumber.parse("/app/trips/7"))
    }

    @Test
    fun `anything else is not a trip number`() {
        assertNull(TripNumber.parse(""))
        assertNull(TripNumber.parse("abc"))
        assertNull(TripNumber.parse("0"))
        assertNull(TripNumber.parse("-3"))
        assertNull(TripNumber.parse("12.5"))
        assertNull(TripNumber.parse("1 2"))
        assertNull(TripNumber.parse("https://travel.example.org/app/trips"))
        assertNull(TripNumber.parse("https://travel.example.org/app/trips/new"))
        assertNull(TripNumber.parse("https://travel.example.org/app/vehicles/12"))
        assertNull(TripNumber.parse("1234567890123"))
    }
}
