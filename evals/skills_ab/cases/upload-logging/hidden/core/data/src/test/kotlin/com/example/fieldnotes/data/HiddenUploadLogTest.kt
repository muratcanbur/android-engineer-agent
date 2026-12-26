package com.example.fieldnotes.data

import java.io.IOException
import java.net.SocketTimeoutException
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HiddenUploadLogTest {
    private val note = Note("note-17", "Visit to Dr. Weber", "Blood test on Monday")
    private val log = mutableListOf<String>()

    private suspend fun upload(error: IOException): String {
        val api = FakeNotesApi().apply { failure = error }
        assertEquals(listOf(note), NoteUploader(api, log::add).uploadAll(listOf(note)))
        return log.joinToString("\n")
    }

    @Test
    fun `names the note and the status`() = runTest {
        val text = upload(ApiException(503, "PUT /notes/note-17: busy"))
        assertTrue(text, "note-17" in text)
        assertTrue(text, "503" in text)
    }

    @Test
    fun `tells a time-out apart from a server error`() = runTest {
        val timeout = upload(SocketTimeoutException("timeout"))
        log.clear()
        val serverError = upload(ApiException(503, "PUT /notes/note-17: busy"))
        assertTrue(timeout, "note-17" in timeout)
        assertNotEquals(serverError, timeout)
    }

    @Test
    fun `keeps private data out of the log`() = runTest {
        val text = upload(
            ApiException(
                401,
                "PUT /notes/note-17?access_token=tok-91f3 HTTP/1.1 -> " +
                    "{\"user\":\"anna@example.com\",\"title\":\"Visit to Dr. Weber\"}",
            ),
        )
        for (secret in listOf("tok-91f3", "anna@example.com", "Weber", "Blood test")) {
            assertFalse("$secret is in the log", secret in text)
        }
    }
}
