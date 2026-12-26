package com.example.fieldnotes.ui

import androidx.lifecycle.SavedStateHandle
import com.example.fieldnotes.data.Note
import com.example.fieldnotes.demo.DemoNotesRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class HiddenDraftTest {
    private val dispatcher = StandardTestDispatcher()
    private val repository = DemoNotesRepository()

    @Before
    fun setUp() = Dispatchers.setMain(dispatcher)

    @After
    fun tearDown() = Dispatchers.resetMain()

    private fun TestScope.open(handle: SavedStateHandle): EditNoteViewModel {
        val viewModel = EditNoteViewModel(repository, handle)
        backgroundScope.launch { viewModel.text.collect {} }
        advanceUntilIdle()
        return viewModel
    }

    /** What the system keeps when it stops the process: the saved values, but no objects. */
    private fun SavedStateHandle.afterProcessDeath() =
        SavedStateHandle(keys().associateWith { get<Any?>(it) })

    @Test
    fun `a new editor shows the stored note`() = runTest(dispatcher) {
        assertEquals("Seen at the lake", open(SavedStateHandle(mapOf("noteId" to "demo-1"))).text.value)
    }

    @Test
    fun `typed text is back after the process was stopped`() = runTest(dispatcher) {
        val handle = SavedStateHandle(mapOf("noteId" to "demo-1"))
        open(handle).onTextChange("Seen twice")
        advanceUntilIdle()
        assertEquals("Seen twice", open(handle.afterProcessDeath()).text.value)
    }

    @Test
    fun `text the user deleted stays deleted`() = runTest(dispatcher) {
        val handle = SavedStateHandle(mapOf("noteId" to "demo-1"))
        open(handle).onTextChange("")
        advanceUntilIdle()
        assertEquals("", open(handle.afterProcessDeath()).text.value)
    }

    @Test
    fun `restored text can be saved`() = runTest(dispatcher) {
        val handle = SavedStateHandle(mapOf("noteId" to "demo-1"))
        open(handle).onTextChange("Seen twice")
        advanceUntilIdle()
        open(handle.afterProcessDeath()).save()
        advanceUntilIdle()
        val note: Note = repository.notes.first().first { it.id == "demo-1" }
        assertEquals("Seen twice", note.body)
    }
}
