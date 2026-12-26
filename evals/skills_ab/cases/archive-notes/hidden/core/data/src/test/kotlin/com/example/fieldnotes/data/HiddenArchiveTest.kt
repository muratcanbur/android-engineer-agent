package com.example.fieldnotes.data

import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

class HiddenArchiveTest {
    private val repository =
        OfflineFirstNotesRepository(FakeNotesApi(listOf(Note("1", "Birds"), Note("2", "Trees"))))

    private suspend fun archived() = repository.notes.first().filter { it.archived }.map { it.id }

    @Test
    fun `archives and restores one note`() = runTest {
        repository.refresh()
        repository.setArchived("1", true)
        assertEquals(listOf("1"), archived())
        repository.setArchived("1", false)
        assertEquals(emptyList<String>(), archived())
    }

    @Test
    fun `a refresh does not bring archived notes back`() = runTest {
        repository.refresh()
        repository.setArchived("1", true)
        repository.refresh()
        assertEquals(listOf("1"), archived())
        assertEquals(2, repository.notes.first().size)
    }
}
