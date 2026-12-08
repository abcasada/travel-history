package com.adamcasada.travel.core.qr

import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader

/**
 * Finds a QR code in one camera frame's luminance (the Y plane CameraX hands the analyzer),
 * on the device: no image leaves the phone and no scanning service is involved (D-310).
 */
object QrDecoder {
    private val HINTS = mapOf(
        DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE),
        DecodeHintType.TRY_HARDER to true,
    )

    /**
     * [luminance] is `rowStride * height` bytes (the last row may be only `width` long); returns
     * the code's text, or null when there's no readable code in the frame.
     */
    fun decode(luminance: ByteArray, width: Int, height: Int, rowStride: Int = width): String? {
        require(rowStride >= width && luminance.size >= rowStride * (height - 1) + width) { "short frame" }
        // PlanarYUVLuminanceSource reads rows at y * dataWidth; pad a short last row.
        val data = if (luminance.size >= rowStride * height) luminance else luminance.copyOf(rowStride * height)
        val source = PlanarYUVLuminanceSource(data, rowStride, height, 0, 0, width, height, false)
        val reader = QRCodeReader()
        return try {
            reader.decode(BinaryBitmap(HybridBinarizer(source)), HINTS).text
        } catch (_: ReaderException) {
            null
        } finally {
            reader.reset()
        }
    }
}
