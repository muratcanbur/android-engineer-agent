package com.example.fieldnotes.data

import java.io.IOException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class HiddenRetryTest {
    private class ScriptedApi(private val answer: suspend (Int) -> List<Note>) : NotesApi {
        var calls = 0
        override suspend fun fetchNotes(): List<Note> = answer(++calls)
        override suspend fun search(query: String): List<Note> = emptyList()
        override suspend fun setFavourite(id: String, favourite: Boolean) = Unit
        override suspend fun upload(note: Note) = Unit
    }

    @Test
    fun `succeeds on the third attempt after three seconds`() = runTest {
        val api = ScriptedApi { if (it < 3) throw IOException("offline") else listOf(Note("1", "Birds")) }
        val repository = OfflineFirstNotesRepository(api)
        assertEquals(RefreshResult.Updated, repository.refresh())
        assertEquals(3, api.calls)
        assertEquals(3_000L, currentTime)
        assertEquals(1, repository.notes.first().size)
    }

    @Test
    fun `gives up after three attempts`() = runTest {
        val api = ScriptedApi { throw IOException("offline") }
        assertTrue(OfflineFirstNotesRepository(api).refresh() is RefreshResult.Failed)
        assertEquals(3, api.calls)
        assertEquals(3_000L, currentTime)
    }

    @Test
    fun `retries server errors but not client errors`() = runTest {
        val rejected = ScriptedApi { throw ApiException(404, "gone") }
        assertTrue(OfflineFirstNotesRepository(rejected).refresh() is RefreshResult.Failed)
        assertEquals(1, rejected.calls)
        val broken = ScriptedApi { throw ApiException(503, "busy") }
        assertTrue(OfflineFirstNotesRepository(broken).refresh() is RefreshResult.Failed)
        assertEquals(3, broken.calls)
    }

    @Test
    fun `a cancelled refresh reports nothing`() = runTest {
        for (cancelledAttempt in 1..3) {
            val api = ScriptedApi { if (it < cancelledAttempt) throw IOException("offline") else awaitCancellation() }
            var result: RefreshResult? = null
            val job = launch { result = OfflineFirstNotesRepository(api).refresh() }
            testScheduler.advanceTimeBy(10_000)
            job.cancel()
            advanceUntilIdle()
            assertNull("attempt $cancelledAttempt", result)
            assertEquals(cancelledAttempt, api.calls)
        }
    }
}
