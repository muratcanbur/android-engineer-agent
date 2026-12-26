package com.example.fieldnotes.ui

import com.example.fieldnotes.data.Note
import com.example.fieldnotes.data.NotesRepository
import com.example.fieldnotes.data.RefreshResult
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** Waits long enough between inputs that any usual debounce has passed. */
@OptIn(ExperimentalCoroutinesApi::class)
class HiddenSearchTest {
    private class SlowRepository : NotesRepository {
        val queries = mutableListOf<String>()
        override val notes: Flow<List<Note>> = flowOf(emptyList())
        override suspend fun refresh(): RefreshResult = RefreshResult.Updated
        override suspend fun toggleFavourite(id: String) = Unit
        override suspend fun save(note: Note) = Unit
        override suspend fun search(query: String): List<Note> {
            queries += query
            delay(if (query == "slow") 20_000 else 100)
            if (query == "broken") throw IOException("offline")
            return listOf(Note(query, "Result for $query"))
        }
    }

    private val dispatcher = StandardTestDispatcher()
    private val repository = SlowRepository()

    @Before
    fun setUp() = Dispatchers.setMain(dispatcher)

    @After
    fun tearDown() = Dispatchers.resetMain()

    private fun search(block: suspend TestScope.(SearchViewModel) -> Unit) = runTest(dispatcher) {
        val viewModel = SearchViewModel(repository)
        backgroundScope.launch { viewModel.state.collect {} }
        block(viewModel)
    }

    private fun SearchViewModel.found() = state.value.results.map { it.id }

    @Test
    fun `shows results for the text`() = search { viewModel ->
        viewModel.onQueryChange("oak")
        advanceUntilIdle()
        assertEquals("oak", viewModel.state.value.query)
        assertEquals(listOf("oak"), viewModel.found())
    }

    @Test
    fun `a slow older search does not replace newer results or raise an error`() = search { viewModel ->
        viewModel.onQueryChange("slow")
        advanceTimeBy(3_000)
        viewModel.onQueryChange("oak")
        advanceTimeBy(3_000)
        assertEquals(listOf("oak"), viewModel.found())
        assertFalse(viewModel.state.value.error)
        advanceUntilIdle()
        assertEquals(listOf("oak"), viewModel.found())
        assertFalse(viewModel.state.value.error)
    }

    @Test
    fun `clearing the text during a search leaves no results and no error`() = search { viewModel ->
        viewModel.onQueryChange("slow")
        advanceTimeBy(3_000)
        viewModel.onQueryChange("  ")
        advanceUntilIdle()
        assertEquals(emptyList<String>(), viewModel.found())
        assertFalse(viewModel.state.value.error)
        assertEquals(listOf("slow"), repository.queries)
    }

    @Test
    fun `search works again after an error`() = search { viewModel ->
        viewModel.onQueryChange("broken")
        advanceUntilIdle()
        assertTrue(viewModel.state.value.error)
        viewModel.onQueryChange("oak")
        advanceUntilIdle()
        assertFalse(viewModel.state.value.error)
        assertEquals(listOf("oak"), viewModel.found())
    }
}
