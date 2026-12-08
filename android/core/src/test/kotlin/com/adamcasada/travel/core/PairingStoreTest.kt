package com.adamcasada.travel.core

import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.pairing.PairingStore
import com.adamcasada.travel.core.pairing.RecordStore
import com.adamcasada.travel.core.pairing.SecretBox
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull

/** A stand-in for the Keystore box: a fixed XOR "key" and a one-byte check, like GCM's tag. */
class FakeBox(private val key: Byte = 0x5a) : SecretBox {
    override fun seal(plain: ByteArray) = byteArrayOf(key) + plain.map { (it.toInt() xor key.toInt()).toByte() }

    override fun open(sealed: ByteArray): ByteArray {
        require(sealed.isNotEmpty() && sealed[0] == key) { "wrong key" }
        return sealed.drop(1).map { (it.toInt() xor key.toInt()).toByte() }.toByteArray()
    }
}

class MemoryRecords : RecordStore {
    var text: String? = null

    override fun read() = text

    override fun write(text: String) {
        this.text = text
    }

    override fun clear() {
        text = null
    }
}

class PairingStoreTest {
    private val records = MemoryRecords()
    private val pairing = Pairing("https://t.example.org", TOKEN)

    @Test
    fun `round trip, with the token only sealed at rest`() {
        PairingStore(records, FakeBox()).save(pairing)

        assertEquals(pairing, PairingStore(records, FakeBox()).load())
        assertFalse(TOKEN in records.text!!)
        assertFalse("upl_" in records.text!!)
    }

    @Test
    fun `a record the key can't open counts as not paired`() {
        PairingStore(records, FakeBox(1)).save(pairing)

        assertNull(PairingStore(records, FakeBox(2)).load())
    }

    @Test
    fun `nothing stored, a damaged record or an unknown version count as not paired`() {
        val store = PairingStore(records, FakeBox())
        assertNull(store.load())
        records.text = "{not json"
        assertNull(store.load())
        records.text = """{"version":2,"server":"https://t.example.org","sealedToken":"AA=="}"""
        assertNull(store.load())
    }

    @Test
    fun `clear forgets the pairing`() {
        val store = PairingStore(records, FakeBox())
        store.save(pairing)
        store.clear()

        assertNull(store.load())
    }
}
