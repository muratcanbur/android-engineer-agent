package com.example.fieldnotes.data

class FakeNotesApi(var notes: List<Note> = emptyList()) : NotesApi {
    var failure: Exception? = null

    override suspend fun fetchNotes(): List<Note> {
        failure?.let { throw it }
        return notes
    }

    override suspend fun search(query: String): List<Note> = notes.filter { query in it.title }

    override suspend fun setFavourite(id: String, favourite: Boolean) {
        failure?.let { throw it }
    }

    override suspend fun upload(note: Note) {
        failure?.let { throw it }
    }
}
