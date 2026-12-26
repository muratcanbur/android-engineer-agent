package com.example.fieldnotes.data

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

sealed interface RefreshResult {
    data object Updated : RefreshResult
    data class Failed(val cause: Throwable) : RefreshResult
}

interface NotesRepository {
    val notes: Flow<List<Note>>
    suspend fun refresh(): RefreshResult
    suspend fun search(query: String): List<Note>
    suspend fun toggleFavourite(id: String)
    suspend fun setArchived(id: String, archived: Boolean)
    suspend fun save(note: Note)
}

class OfflineFirstNotesRepository(private val api: NotesApi) : NotesRepository {
    private val cache = MutableStateFlow<List<Note>>(emptyList())

    override val notes: Flow<List<Note>> = cache.asStateFlow()

    override suspend fun refresh(): RefreshResult =
        try {
            val fetched = api.fetchNotes()
            cache.update { current ->
                val archived = current.filter { it.archived }.map { it.id }.toSet()
                fetched.map { it.copy(archived = it.id in archived) }
            }
            RefreshResult.Updated
        } catch (e: Exception) {
            RefreshResult.Failed(e)
        }

    override suspend fun search(query: String): List<Note> = api.search(query)

    override suspend fun toggleFavourite(id: String) {
        val updated = cache.value.map { note ->
            if (note.id == id) note.copy(favourite = !note.favourite) else note
        }
        val changed = updated.firstOrNull { it.id == id } ?: return
        api.setFavourite(id, changed.favourite)
        cache.value = updated
    }

    override suspend fun setArchived(id: String, archived: Boolean) = cache.update { notes ->
        notes.map { if (it.id == id) it.copy(archived = archived) else it }
    }

    override suspend fun save(note: Note) {
        api.upload(note)
        cache.value = cache.value.filterNot { it.id == note.id } + note
    }
}
