package com.adamcasada.travel.platform

import android.content.Context
import androidx.core.content.edit
import com.adamcasada.travel.core.pairing.RecordStore

/** One record in the app's private SharedPreferences (excluded from backup and transfer). */
class PrefsRecordStore(context: Context, name: String) : RecordStore {
    private val prefs = context.getSharedPreferences(name, Context.MODE_PRIVATE)

    override fun read(): String? = prefs.getString(KEY, null)

    override fun write(text: String) = prefs.edit(commit = true) { putString(KEY, text) }

    override fun clear() = prefs.edit(commit = true) { remove(KEY) }

    private companion object {
        const val KEY = "record"
    }
}
