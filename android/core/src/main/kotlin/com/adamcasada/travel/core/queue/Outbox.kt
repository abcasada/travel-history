package com.adamcasada.travel.core.queue

import com.adamcasada.travel.core.upload.ChunkSource
import com.adamcasada.travel.core.upload.FileChunkSource
import java.io.File
import java.io.IOException
import java.io.InputStream

/** A file larger than the copy's limit; nothing of it is kept. */
class TooLargeException(val maxBytes: Long) : IOException("the file is larger than ${maxBytes / (1024 * 1024)} MiB")

/**
 * The app's private copies of shared files (`filesDir/outbox/`). A shared file's read grant ends
 * with the share, so each photo is copied here first and uploaded from the copy (D-310). Names are
 * the queue items' local ids; nothing about the original file name is kept here.
 */
class FileOutbox(private val dir: File) {
    init {
        dir.mkdirs()
    }

    /**
     * Copies [input] to a new file called [name] and returns its size. The copy is written under
     * a temporary name and renamed when complete, so a crash never leaves a half file that looks
     * like a photo. Stops with an [IOException] past [maxBytes].
     */
    fun save(name: String, input: InputStream, maxBytes: Long = MAX_COPY_BYTES): Long {
        val target = fileFor(name)
        val temp = File(dir, "$name$TEMP_SUFFIX")
        var total = 0L
        try {
            temp.outputStream().use { out ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val n = input.read(buffer)
                    if (n < 0) break
                    total += n
                    if (total > maxBytes) throw TooLargeException(maxBytes)
                    out.write(buffer, 0, n)
                }
            }
            if (!temp.renameTo(target)) throw IOException("couldn't save the copy")
        } catch (e: IOException) {
            temp.delete()
            throw e
        }
        return total
    }

    /** The copy as an upload source, or null when it's gone. */
    fun source(name: String): ChunkSource? = fileFor(name).takeIf { it.isFile }?.let { FileChunkSource(it) }

    fun delete(name: String) {
        fileFor(name).delete()
    }

    fun names(): List<String> = dir.list()?.toList().orEmpty()

    /**
     * Deletes copies no queue item names, and temporary files, but only those untouched for
     * [minAgeMillis]: a share being staged right now isn't in the queue yet. Returns how many.
     */
    fun sweep(referenced: Set<String>, now: Long, minAgeMillis: Long = DEFAULT_MIN_AGE_MS): Int {
        var removed = 0
        for (file in dir.listFiles().orEmpty()) {
            val stale = now - file.lastModified() >= minAgeMillis
            if (file.isFile && stale && file.name !in referenced && file.delete()) removed++
        }
        return removed
    }

    private fun fileFor(name: String): File {
        require(NAME.matches(name)) { "bad outbox name" }
        return File(dir, name)
    }

    companion object {
        const val TEMP_SUFFIX = ".part"
        const val MAX_COPY_BYTES = 100L * 1024 * 1024
        const val DEFAULT_MIN_AGE_MS = 60 * 60 * 1000L
        private val NAME = Regex("[A-Za-z0-9-]{1,64}")
    }
}
