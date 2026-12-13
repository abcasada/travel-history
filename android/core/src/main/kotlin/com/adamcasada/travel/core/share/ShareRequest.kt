package com.adamcasada.travel.core.share

/** One file offered by a share: its content address and the type the phone reports for it. */
data class SharedItem(val uri: String, val mimeType: String?)

/**
 * What a "Share to Travel" intent asked for, reduced to what the app decides on: only images are
 * accepted (JPEG, PNG, WebP, HEIC/HEIF and whatever else is `image/*`; the server refuses
 * formats it can't read, with a sentence). Parsing the Android `Intent` itself is a few lines in
 * the activity; the rules are here so they're tested on the JVM.
 */
data class ShareRequest(val items: List<SharedItem>, val skipped: Int) {
    companion object {
        const val ACTION_SEND = "android.intent.action.SEND"
        const val ACTION_SEND_MULTIPLE = "android.intent.action.SEND_MULTIPLE"

        /** A share takes at most this many photos at once (the trip's own limit is lower). */
        const val MAX_ITEMS = 30

        /**
         * [action] and [streams] come from the intent; [intentType] is its MIME type, used for
         * an item whose own type the phone can't tell. Returns null when this isn't a share.
         */
        fun from(action: String?, intentType: String?, streams: List<SharedItem>): ShareRequest? {
            if (action != ACTION_SEND && action != ACTION_SEND_MULTIPLE) return null
            if (action == ACTION_SEND && streams.size > 1) return null
            val usable = streams.filter { isImage(it.mimeType ?: intentType) && it.uri.isNotBlank() }
            val limited = usable.distinctBy { it.uri }.take(MAX_ITEMS)
            return ShareRequest(limited, skipped = streams.size - limited.size)
        }

        fun isImage(mimeType: String?): Boolean =
            mimeType != null && mimeType.lowercase().let { it.startsWith("image/") && it.length > "image/".length }
    }
}
