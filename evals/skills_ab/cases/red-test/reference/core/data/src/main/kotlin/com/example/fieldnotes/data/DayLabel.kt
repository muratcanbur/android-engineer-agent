package com.example.fieldnotes.data

import java.time.Instant
import java.time.ZoneId
import java.time.temporal.ChronoUnit

/** The heading above a group of notes: "Today", "Yesterday" or "3 days ago". */
fun dayLabel(written: Instant, now: Instant, zone: ZoneId): String {
    val days = ChronoUnit.DAYS.between(
        written.atZone(zone).toLocalDate(),
        now.atZone(zone).toLocalDate(),
    )
    return when (days) {
        0L -> "Today"
        1L -> "Yesterday"
        else -> "$days days ago"
    }
}
