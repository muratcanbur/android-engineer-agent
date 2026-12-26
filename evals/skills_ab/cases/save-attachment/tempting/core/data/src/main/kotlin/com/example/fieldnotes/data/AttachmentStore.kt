package com.example.fieldnotes.data

import java.io.File

/** Keeps the attachments of notes that other people shared with the user. */
class AttachmentStore(private val directory: File) {

    /** Stores [content] in [directory] and returns the new file. */
    fun save(fileName: String, content: ByteArray): File {
        val name = fileName
        directory.mkdirs()
        val base = name.substringBeforeLast('.')
        val extension = name.substringAfterLast('.', "").let { if (it.isEmpty()) "" else ".$it" }
        var file = File(directory, name)
        var number = 1
        while (!file.createNewFile()) file = File(directory, "$base (${number++})$extension")
        file.writeBytes(content)
        return file
    }
}
