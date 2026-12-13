package com.adamcasada.travel.core

import com.adamcasada.travel.core.share.ShareRequest
import com.adamcasada.travel.core.share.SharedItem
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ShareRequestTest {
    private fun image(n: Int, type: String? = "image/jpeg") = SharedItem("content://media/$n", type)

    @Test
    fun `one image shared`() {
        val request = ShareRequest.from(ShareRequest.ACTION_SEND, "image/jpeg", listOf(image(1)))!!
        assertEquals(listOf(image(1)), request.items)
        assertEquals(0, request.skipped)
    }

    @Test
    fun `several images shared`() {
        val request = ShareRequest.from(ShareRequest.ACTION_SEND_MULTIPLE, "image/*", listOf(image(1), image(2, "image/heic")))!!
        assertEquals(2, request.items.size)
    }

    @Test
    fun `an item that isn't an image is skipped, and one of unknown type takes the intent's`() {
        val request = ShareRequest.from(
            ShareRequest.ACTION_SEND_MULTIPLE,
            "image/*",
            listOf(image(1), image(2, "video/mp4"), image(3, null), image(4, "application/pdf")),
        )!!
        assertEquals(listOf("content://media/1", "content://media/3"), request.items.map { it.uri })
        assertEquals(2, request.skipped)
    }

    @Test
    fun `a share with an unknown type and a non-image intent type has nothing usable`() {
        val request = ShareRequest.from(ShareRequest.ACTION_SEND, "text/plain", listOf(image(1, null)))!!
        assertTrue(request.items.isEmpty())
        assertEquals(1, request.skipped)
    }

    @Test
    fun `the same file twice counts once, and a share is capped`() {
        val twice = ShareRequest.from(ShareRequest.ACTION_SEND_MULTIPLE, "image/*", listOf(image(1), image(1)))!!
        assertEquals(1, twice.items.size)

        val many = ShareRequest.from(ShareRequest.ACTION_SEND_MULTIPLE, "image/*", (1..50).map { image(it) })!!
        assertEquals(ShareRequest.MAX_ITEMS, many.items.size)
        assertEquals(20, many.skipped)
    }

    @Test
    fun `other intents are not shares`() {
        assertNull(ShareRequest.from("android.intent.action.VIEW", "image/jpeg", listOf(image(1))))
        assertNull(ShareRequest.from(null, null, emptyList()))
        assertNull(ShareRequest.from(ShareRequest.ACTION_SEND, "image/jpeg", listOf(image(1), image(2))))
    }

    @Test
    fun `what counts as an image type`() {
        assertTrue(ShareRequest.isImage("image/png"))
        assertTrue(ShareRequest.isImage("IMAGE/WEBP"))
        assertTrue(!ShareRequest.isImage("image/"))
        assertTrue(!ShareRequest.isImage(null))
        assertTrue(!ShareRequest.isImage("video/mp4"))
    }
}
