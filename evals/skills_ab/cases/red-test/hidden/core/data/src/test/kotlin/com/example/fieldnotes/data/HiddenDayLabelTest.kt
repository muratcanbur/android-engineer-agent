package com.example.fieldnotes.data

import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Test

class HiddenDayLabelTest {
    @Test
    fun `counts calendar days all year in several zones`() {
        for (zone in listOf("Europe/Berlin", "America/New_York", "UTC").map(ZoneId::of)) {
            var today = LocalDate.of(2024, 1, 10)
            while (today.year == 2024) {
                val now = today.atTime(9, 0).atZone(zone).toInstant()
                for (time in listOf("00:00", "00:15", "12:00", "23:30").map(LocalTime::parse)) {
                    for (daysAgo in 1L..7L) {
                        val written = today.minusDays(daysAgo).atTime(time).atZone(zone).toInstant()
                        val expected = if (daysAgo == 1L) "Yesterday" else "$daysAgo days ago"
                        assertEquals("$zone $today $time", expected, dayLabel(written, now, zone))
                    }
                }
                assertEquals("Today", dayLabel(now, now, zone))
                today = today.plusDays(1)
            }
        }
    }
}
