package com.adamcasada.travel.core

import com.adamcasada.travel.core.queue.FileOutbox
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.File
import java.io.IOException
import kotlin.io.path.createTempDirectory
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class OutboxTest {
    private lateinit var dir: File
    private lateinit var outbox: FileOutbox

    @Before
    fun setUp() {
        dir = createTempDirectory("outbox-test").toFile()
        outbox = FileOutbox(File(dir, "outbox"))
    }

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    @Test
    fun `saves a copy and reads it back as a source`() {
        val bytes = ByteArray(1000) { it.toByte() }

        assertEquals(1000, outbox.save("abc-1", bytes.inputStream()))

        val source = assertNotNull(outbox.source("abc-1"))
        assertEquals(1000, source.size)
        assertContentEquals(bytes.copyOfRange(100, 300), source.open(100, 200).readBytes())
        assertEquals(listOf("abc-1"), outbox.names())
    }

    @Test
    fun `a copy over the limit is refused and leaves nothing behind`() {
        assertFailsWith<IOException> { outbox.save("big", ByteArray(100).inputStream(), maxBytes = 50) }

        assertNull(outbox.source("big"))
        assertTrue(outbox.names().isEmpty())
    }

    @Test
    fun `a read that fails halfway leaves nothing behind`() {
        val broken = object : java.io.InputStream() {
            var n = 0

            override fun read(): Int = throw IOException("gone")

            override fun read(b: ByteArray, off: Int, len: Int): Int {
                if (n++ == 0) return 10
                throw IOException("gone")
            }
        }

        assertFailsWith<IOException> { outbox.save("half", broken) }

        assertTrue(outbox.names().isEmpty())
    }

    @Test
    fun `names that could leave the directory are refused`() {
        assertFailsWith<IllegalArgumentException> { outbox.save("../x", ByteArray(1).inputStream()) }
        assertFailsWith<IllegalArgumentException> { outbox.source("a/b") }
    }

    @Test
    fun `delete removes the copy`() {
        outbox.save("abc", ByteArray(5).inputStream())
        outbox.delete("abc")
        outbox.delete("abc")
        assertNull(outbox.source("abc"))
    }

    @Test
    fun `sweep deletes only old unreferenced files`() {
        outbox.save("kept", ByteArray(5).inputStream())
        outbox.save("orphan-old", ByteArray(5).inputStream())
        outbox.save("orphan-new", ByteArray(5).inputStream())
        val now = 10_000_000L
        File(dir, "outbox/kept").setLastModified(now - 7_200_000)
        File(dir, "outbox/orphan-old").setLastModified(now - 7_200_000)
        File(dir, "outbox/orphan-new").setLastModified(now - 60_000)

        val removed = outbox.sweep(setOf("kept"), now)

        assertEquals(1, removed)
        assertEquals(setOf("kept", "orphan-new"), outbox.names().toSet())
    }
}
