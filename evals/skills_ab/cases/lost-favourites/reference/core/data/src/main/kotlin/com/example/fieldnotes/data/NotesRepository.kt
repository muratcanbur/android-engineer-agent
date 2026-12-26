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
    suspend fun save(note: Note)
}

class OfflineFirstNotesRepository(private val api: NotesApi) : NotesRepository {
    private val cache = MutableStateFlow<List<Note>>(emptyList())

    override val notes: Flow<List<Note>> = cache.asStateFlow()

    override suspend fun refresh(): RefreshResult =
        try {
            cache.value = api.fetchNotes()
            RefreshResult.Updated
        } catch (e: Exception) {
            RefreshResult.Failed(e)
        }

    override suspend fun search(query: String): List<Note> = api.search(query)

    override suspend fun toggleFavourite(id: String) {
        val note = cache.value.firstOrNull { it.id == id } ?: return
        val favourite = !note.favourite
        api.setFavourite(id, favourite)
        cache.update { notes -> notes.map { if (it.id == id) it.copy(favourite = favourite) else it } }
    }

    override suspend fun save(note: Note) {
        api.upload(note)
        cache.value = cache.value.filterNot { it.id == note.id } + note
    }
}
