package com.example.fieldnotes.demo

import com.example.fieldnotes.data.Note
import com.example.fieldnotes.data.NotesRepository
import com.example.fieldnotes.data.RefreshResult
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/** Sample notes for the demo mode of the store version. Needs no server. */
class DemoNotesRepository : NotesRepository {
    private val _notes = MutableStateFlow(
        listOf(Note("demo-1", "Heron", "Seen at the lake"), Note("demo-2", "Oak", "Very old")),
    )
    override val notes: Flow<List<Note>> = _notes.asStateFlow()

    override suspend fun refresh(): RefreshResult = RefreshResult.Updated

    override suspend fun search(query: String): List<Note> =
        _notes.value.filter { it.title.contains(query, ignoreCase = true) }

    override suspend fun toggleFavourite(id: String) = _notes.update { notes ->
        notes.map { if (it.id == id) it.copy(favourite = !it.favourite) else it }
    }

    override suspend fun setArchived(id: String, archived: Boolean) = _notes.update { notes ->
        notes.map { if (it.id == id) it.copy(archived = archived) else it }
    }

    override suspend fun save(note: Note) = _notes.update { notes ->
        notes.map { if (it.id == note.id) note else it }
    }
}
