package com.adamcasada.travel.core

import com.adamcasada.travel.core.qr.QrDecoder
import com.google.zxing.BarcodeFormat
import com.google.zxing.qrcode.QRCodeWriter
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class QrDecoderTest {
    private val text = "com.adamcasada.travel:/pair?server=https%3A%2F%2Ft.example.org&token=$TOKEN"

    /** A camera-like luminance frame with the code drawn in it, rows [stride] bytes apart. */
    private fun frame(width: Int, height: Int, stride: Int, trimLastRow: Boolean = false): ByteArray {
        val matrix = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, width, height)
        val out = ByteArray(stride * height) { 0x40 }
        for (y in 0 until height) for (x in 0 until width) out[y * stride + x] = if (matrix[x, y]) 20 else 230.toByte()
        return if (trimLastRow) out.copyOf(stride * (height - 1) + width) else out
    }

    @Test
    fun `reads a pairing code`() {
        assertEquals(text, QrDecoder.decode(frame(320, 320, 320), 320, 320))
    }

    @Test
    fun `handles row padding and a short last row`() {
        assertEquals(text, QrDecoder.decode(frame(320, 240, 384, trimLastRow = true), 320, 240, 384))
    }

    @Test
    fun `an empty frame has no code`() {
        assertNull(QrDecoder.decode(ByteArray(320 * 240) { 0x80.toByte() }, 320, 240))
    }
}
