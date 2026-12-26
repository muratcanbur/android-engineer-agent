package com.example.fieldnotes.data

import java.io.IOException
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

class NoteUploaderTest {
    @Test
    fun `returns the notes that failed`() = runTest {
        val api = FakeNotesApi().apply { failure = IOException("offline") }
        val notes = listOf(Note("1", "Birds"))
        assertEquals(notes, NoteUploader(api) {}.uploadAll(notes))
    }
}
