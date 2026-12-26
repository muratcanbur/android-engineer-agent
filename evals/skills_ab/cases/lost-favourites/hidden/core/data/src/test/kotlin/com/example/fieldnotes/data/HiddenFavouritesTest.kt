package com.example.fieldnotes.data

import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import org.junit.Assert.assertEquals
import org.junit.Test

class HiddenFavouritesTest {
    private class Api(size: Int, private val beforeAnswer: suspend (String) -> Unit) : NotesApi {
        private val notes = List(size) { Note("$it", "Note $it") }
        override suspend fun fetchNotes(): List<Note> = notes
        override suspend fun search(query: String): List<Note> = emptyList()
        override suspend fun setFavourite(id: String, favourite: Boolean) = beforeAnswer(id)
        override suspend fun upload(note: Note) = Unit
    }

    private suspend fun NotesRepository.favourites() =
        notes.first().filter { it.favourite }.map { it.id }.toSet()

    @Test
    fun `keeps every star when the answers overlap`() = runTest {
        val repository = OfflineFirstNotesRepository(Api(3) { delay(1_000L - it.toInt() * 100) })
        repository.refresh()
        listOf("0", "1", "2").map { launch { repository.toggleFavourite(it) } }.forEach { it.join() }
        assertEquals(setOf("0", "1", "2"), repository.favourites())
    }

    @Test
    fun `keeps every star when the taps are handled on several threads`() = runBlocking {
        val repository = OfflineFirstNotesRepository(Api(3_000) { })
        repository.refresh()
        withContext(Dispatchers.Default) {
            repeat(3_000) { id -> launch { repository.toggleFavourite("$id") } }
        }
        assertEquals(3_000, repository.favourites().size)
    }

    @Test
    fun `a rejected star is not shown afterwards`() = runTest {
        val repository = OfflineFirstNotesRepository(Api(2) { if (it == "1") throw IOException("offline") })
        repository.refresh()
        repository.toggleFavourite("0")
        runCatching { repository.toggleFavourite("1") }
        assertEquals(setOf("0"), repository.favourites())
    }

    @Test
    fun `a second tap removes the star`() = runTest {
        val repository = OfflineFirstNotesRepository(Api(1) { })
        repository.refresh()
        repository.toggleFavourite("0")
        repository.toggleFavourite("0")
        assertEquals(emptySet<String>(), repository.favourites())
    }
}
