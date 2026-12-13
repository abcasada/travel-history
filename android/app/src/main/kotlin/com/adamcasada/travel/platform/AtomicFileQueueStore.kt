package com.adamcasada.travel.platform

import android.util.AtomicFile
import com.adamcasada.travel.core.queue.QueueStore
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException

/**
 * The upload queue as one JSON file (`filesDir/queue.json`), replaced atomically on every
 * write: a process killed mid-write leaves the previous complete file (docs/design/android-patterns.md "State").
 */
class AtomicFileQueueStore(file: File) : QueueStore {
    private val atomic = AtomicFile(file)

    override fun read(): String? =
        try {
            atomic.readFully().toString(Charsets.UTF_8)
        } catch (_: FileNotFoundException) {
            null
        } catch (_: IOException) {
            null
        }

    override fun write(text: String) {
        val out = atomic.startWrite()
        try {
            out.write(text.toByteArray(Charsets.UTF_8))
            atomic.finishWrite(out)
        } catch (e: IOException) {
            atomic.failWrite(out)
            throw e
        }
    }
}
