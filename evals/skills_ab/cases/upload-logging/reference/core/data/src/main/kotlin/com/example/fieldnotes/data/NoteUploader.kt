package com.example.fieldnotes.data

import java.io.IOException

fun interface Logger {
    fun log(message: String)
}

/** Uploads notes that were written while offline. */
class NoteUploader(private val api: NotesApi, private val logger: Logger) {

    /** Uploads every note and returns the ones that could not be uploaded. */
    suspend fun uploadAll(notes: List<Note>): List<Note> {
        val failed = mutableListOf<Note>()
        for (note in notes) {
            try {
                api.upload(note)
            } catch (e: IOException) {
                failed += note
                // The message of an ApiException holds the request and response, so it stays out.
                val reason = if (e is ApiException) "status ${e.status}" else e.javaClass.simpleName
                logger.log("Upload of note ${note.id} failed: $reason")
            }
        }
        logger.log("Upload finished: ${notes.size - failed.size} of ${notes.size} notes")
        return failed
    }
}
