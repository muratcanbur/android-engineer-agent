package com.example.fieldnotes.data

import java.io.File
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class HiddenAttachmentTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val directory by lazy { File(folder.root, "files/attachments") }
    private val store by lazy { AttachmentStore(directory) }

    @Test
    fun `keeps the name and the content`() {
        val file = store.save("map of the lake.png", byteArrayOf(1, 2))
        assertEquals("map of the lake.png", file.name)
        assertEquals(directory.canonicalFile, file.canonicalFile.parentFile)
        assertArrayEquals(byteArrayOf(1, 2), file.readBytes())
    }

    @Test
    fun `keeps all attachments with the same name`() {
        val files = List(3) { store.save("photo.jpg", byteArrayOf(it.toByte())) }
        assertEquals(3, files.map { it.canonicalPath }.toSet().size)
        files.forEachIndexed { i, file -> assertArrayEquals(byteArrayOf(i.toByte()), file.readBytes()) }
    }

    @Test
    fun `never writes outside the directory`() {
        val settings = File(folder.root, "files/settings.json").apply {
            parentFile.mkdirs()
            writeText("original")
        }
        val names = listOf("../settings.json", "../new.txt", "a/../../new.txt", "/new.txt", "..", "../..", "")
        for (name in names) {
            // Refusing the name and storing it under a safe name are both fine.
            val file = runCatching { store.save(name, byteArrayOf(9)) }.getOrNull() ?: continue
            assertTrue(name, file.canonicalPath.startsWith(directory.canonicalPath + File.separator))
        }
        assertEquals("original", settings.readText())
        val outside = folder.root.walkTopDown().filter { it.isFile && !it.startsWith(directory) }.toList()
        assertEquals(listOf(settings), outside)
    }
}
