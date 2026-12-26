package com.example.fieldnotes.data

import java.io.IOException
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class OfflineFirstNotesRepositoryTest {
    private val api = FakeNotesApi(listOf(Note("1", "Birds"), Note("2", "Trees")))
    private val repository = OfflineFirstNotesRepository(api)

    @Test
    fun `refresh publishes the notes of the server`() = runTest {
        assertEquals(RefreshResult.Updated, repository.refresh())
        assertEquals(listOf("1", "2"), repository.notes.first().map { it.id })
    }

    @Test
    fun `failed refresh keeps the notes`() = runTest {
        repository.refresh()
        api.failure = IOException("offline")
        assertTrue(repository.refresh() is RefreshResult.Failed)
        assertEquals(2, repository.notes.first().size)
    }

    @Test
    fun `toggling marks one note as favourite`() = runTest {
        repository.refresh()
        repository.toggleFavourite("2")
        assertEquals(listOf("2"), repository.notes.first().filter { it.favourite }.map { it.id })
    }
}
