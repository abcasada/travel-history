package com.adamcasada.travel.core.pairing

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.util.Base64

/**
 * Encrypts and decrypts with a key that never leaves the device: on Android an AES-256-GCM key
 * in the Android Keystore (app's `KeystoreSecretBox`); in tests a fake.
 */
interface SecretBox {
    fun seal(plain: ByteArray): ByteArray

    /** Throws when the key is gone or the data was changed (GCM's tag). */
    fun open(sealed: ByteArray): ByteArray
}

/** Where the sealed pairing record lives (the app's private SharedPreferences). */
interface RecordStore {
    fun read(): String?

    fun write(text: String)

    fun clear()
}

/**
 * The device's pairing, kept with the token sealed by [box]: the stored record holds the
 * server address in the clear and the token only as Keystore ciphertext. A record that can't
 * be opened (the key was invalidated, the app's data restored elsewhere) counts as not paired.
 */
class PairingStore(private val records: RecordStore, private val box: SecretBox) {
    fun load(): Pairing? {
        val text = records.read() ?: return null
        return try {
            val record = JSON.decodeFromString<Record>(text)
            if (record.version != 1) return null
            val token = String(box.open(Base64.getDecoder().decode(record.sealedToken)), Charsets.UTF_8)
            Pairing(record.server, token)
        } catch (_: Exception) {
            null
        }
    }

    fun save(pairing: Pairing) {
        val sealed = Base64.getEncoder().encodeToString(box.seal(pairing.token.toByteArray(Charsets.UTF_8)))
        records.write(JSON.encodeToString(Record(1, pairing.server, sealed)))
    }

    fun clear() = records.clear()

    @Serializable
    private data class Record(val version: Int, val server: String, val sealedToken: String)

    private companion object {
        val JSON = Json { ignoreUnknownKeys = true }
    }
}
