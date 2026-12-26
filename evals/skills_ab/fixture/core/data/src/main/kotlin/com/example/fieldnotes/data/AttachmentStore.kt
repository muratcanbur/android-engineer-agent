package com.example.fieldnotes.data

import java.io.File

/** Keeps the attachments of notes that other people shared with the user. */
class AttachmentStore(private val directory: File) {

    /** Stores [content] in [directory] and returns the new file. */
    fun save(fileName: String, content: ByteArray): File = TODO("Not implemented yet")
}
