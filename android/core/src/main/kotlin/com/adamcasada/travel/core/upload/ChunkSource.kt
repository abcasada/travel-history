package com.adamcasada.travel.core.upload

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody
import okio.BufferedSink
import okio.source
import java.io.File
import java.io.FileInputStream
import java.io.InputStream
import java.security.MessageDigest

/** The bytes to upload, read a range at a time so a 32 MiB chunk is never held in memory. */
interface ChunkSource {
    val size: Long

    /** A stream of exactly [length] bytes from [offset]. */
    fun open(offset: Long, length: Long): InputStream
}

/** A file in the app's own outbox (the copy taken when the photo was shared, D-310). */
class FileChunkSource(private val file: File) : ChunkSource {
    override val size: Long = file.length()

    override fun open(offset: Long, length: Long): InputStream {
        val input = FileInputStream(file)
        input.channel.position(offset)
        return BoundedInputStream(input, length)
    }
}

/** For tests and small in-memory sources. */
class ByteArrayChunkSource(private val bytes: ByteArray) : ChunkSource {
    override val size: Long = bytes.size.toLong()

    override fun open(offset: Long, length: Long): InputStream =
        bytes.inputStream(offset.toInt(), length.toInt())
}

internal class BoundedInputStream(private val inner: InputStream, private var left: Long) : InputStream() {
    override fun read(): Int {
        if (left <= 0) return -1
        val b = inner.read()
        if (b >= 0) left--
        return b
    }

    override fun read(b: ByteArray, off: Int, len: Int): Int {
        if (left <= 0) return -1
        val n = inner.read(b, off, minOf(len.toLong(), left).toInt())
        if (n > 0) left -= n
        return n
    }

    override fun close() = inner.close()
}

/** Hex SHA-256 of one range, streamed. */
fun ChunkSource.sha256(offset: Long, length: Long): String {
    val digest = MessageDigest.getInstance("SHA-256")
    val buffer = ByteArray(64 * 1024)
    var total = 0L
    open(offset, length).use { input ->
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            digest.update(buffer, 0, n)
            total += n
        }
    }
    if (total != length) throw java.io.IOException("the file changed while it was being read")
    return digest.digest().joinToString("") { "%02x".format(it) }
}

/** A chunk's request body, streamed from the source when OkHttp writes it. */
class ChunkBody(private val source: ChunkSource, private val offset: Long, private val length: Long) : RequestBody() {
    override fun contentType() = OCTET_STREAM

    override fun contentLength() = length

    override fun writeTo(sink: BufferedSink) {
        source.open(offset, length).source().use { sink.writeAll(it) }
    }

    private companion object {
        val OCTET_STREAM = "application/octet-stream".toMediaType()
    }
}
