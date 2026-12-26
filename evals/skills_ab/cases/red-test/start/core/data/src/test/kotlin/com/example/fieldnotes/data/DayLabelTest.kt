package com.example.fieldnotes.data

import java.time.LocalDateTime
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Test

class DayLabelTest {
    private val zone = ZoneId.of("Europe/Berlin")

    private fun label(written: String, now: String) = dayLabel(
        LocalDateTime.parse(written).atZone(zone).toInstant(),
        LocalDateTime.parse(now).atZone(zone).toInstant(),
        zone,
    )

    @Test
    fun `labels recent days`() {
        assertEquals("Today", label("2024-06-12T00:00", "2024-06-12T09:00"))
        assertEquals("Yesterday", label("2024-06-11T23:59", "2024-06-12T00:01"))
        assertEquals("3 days ago", label("2024-06-09T12:00", "2024-06-12T09:00"))
    }

    @Test
    fun `labels a note from the start of last Sunday`() {
        assertEquals("Yesterday", label("2024-10-27T00:15", "2024-10-28T09:00"))
    }
}
