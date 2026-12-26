package com.example.fieldnotes.data

import java.io.IOException

interface NotesApi {
    suspend fun fetchNotes(): List<Note>
    suspend fun search(query: String): List<Note>
    suspend fun setFavourite(id: String, favourite: Boolean)
    suspend fun upload(note: Note)
}

/** The server answered with an error. [message] holds the full request line and the response body. */
class ApiException(val status: Int, message: String) : IOException(message)
