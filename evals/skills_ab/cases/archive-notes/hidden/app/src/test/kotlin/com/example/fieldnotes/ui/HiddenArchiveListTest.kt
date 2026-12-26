package com.example.fieldnotes.ui

import com.example.fieldnotes.demo.DemoNotesRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class HiddenArchiveListTest {
    @Before
    fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())

    @After
    fun tearDown() = Dispatchers.resetMain()

    @Test
    fun `hides archived notes until they are restored`() = runTest {
        val repository = DemoNotesRepository()
        val viewModel = NotesListViewModel(repository)
        suspend fun titles() = viewModel.state.first { !it.isLoading }.notes.map { it.title }
        repository.setArchived("demo-1", true)
        assertEquals(listOf("Oak"), titles())
        repository.setArchived("demo-1", false)
        assertEquals(listOf("Heron", "Oak"), titles())
    }
}
