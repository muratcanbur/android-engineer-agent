package com.example.fieldnotes.data

data class Note(
    val id: String,
    val title: String,
    val body: String = "",
    val favourite: Boolean = false,
    val archived: Boolean = false,
)
