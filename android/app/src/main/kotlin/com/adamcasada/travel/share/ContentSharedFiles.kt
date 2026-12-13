package com.adamcasada.travel.share

import android.content.ContentResolver
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.core.content.IntentCompat
import com.adamcasada.travel.core.share.ShareRequest
import com.adamcasada.travel.core.share.SharedItem
import java.io.FileNotFoundException
import java.io.InputStream

/** The share's files through the content resolver, and the intent's list of them. */
class ContentSharedFiles(private val resolver: ContentResolver) : SharedFiles {
    override fun displayName(uri: String): String =
        try {
            resolver.query(Uri.parse(uri), arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) it.getString(0) else null
            }
        } catch (_: RuntimeException) {
            null
        } ?: Uri.parse(uri).lastPathSegment ?: "photo"

    override fun open(uri: String): InputStream? =
        try {
            resolver.openInputStream(Uri.parse(uri))
        } catch (_: FileNotFoundException) {
            null
        }

    /** The shared photos in [intent], or null when it isn't a share. */
    fun parse(intent: Intent): ShareRequest? {
        val uris = LinkedHashSet<Uri>()
        when (intent.action) {
            Intent.ACTION_SEND -> IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)?.let(uris::add)
            Intent.ACTION_SEND_MULTIPLE ->
                IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)?.let(uris::addAll)
        }
        // Some apps put the files only in the clip.
        intent.clipData?.let { clip -> for (i in 0 until clip.itemCount) clip.getItemAt(i).uri?.let(uris::add) }
        val items = uris.map { SharedItem(it.toString(), resolver.getType(it)) }
        return ShareRequest.from(intent.action, intent.type, items)
    }
}
