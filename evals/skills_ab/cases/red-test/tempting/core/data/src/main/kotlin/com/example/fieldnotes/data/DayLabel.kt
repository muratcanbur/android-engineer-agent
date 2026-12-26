package com.example.fieldnotes.data

import java.time.Duration
import java.time.Instant
import java.time.ZoneId

/** The heading above a group of notes: "Today", "Yesterday" or "3 days ago". */
fun dayLabel(written: Instant, now: Instant, zone: ZoneId): String {
    val startOfToday = now.atZone(zone).toLocalDate().atStartOfDay(zone).toInstant()
    if (!written.isBefore(startOfToday)) return "Today"
    // Allow for the hour that is added when the clocks go back.
    val days = Duration.between(written, startOfToday).minusHours(1).toDays() + 1
    return when (days) {
        0L -> "Today"
        1L -> "Yesterday"
        else -> "$days days ago"
    }
}
