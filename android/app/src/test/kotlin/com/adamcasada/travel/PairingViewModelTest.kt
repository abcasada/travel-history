package com.adamcasada.travel

import com.adamcasada.travel.core.pairing.PairLinkException.Reason
import com.adamcasada.travel.core.pairing.Pairing
import com.adamcasada.travel.core.pairing.PairingStore
import com.adamcasada.travel.core.pairing.RecordStore
import com.adamcasada.travel.core.pairing.SecretBox
import com.adamcasada.travel.pairing.PairingCheck
import com.adamcasada.travel.pairing.PairingViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Before
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

private const val TOKEN = "upl_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
private const val LINK = "com.adamcasada.travel:/pair?server=https%3A%2F%2Ft.example.org&token=$TOKEN"

private class PlainBox : SecretBox {
    override fun seal(plain: ByteArray) = plain.reversedArray()

    override fun open(sealed: ByteArray) = sealed.reversedArray()
}

private class Records : RecordStore {
    var text: String? = null

    override fun read() = text

    override fun write(text: String) {
        this.text = text
    }

    override fun clear() {
        text = null
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class PairingViewModelTest {
    private val dispatcher = UnconfinedTestDispatcher()
    private val records = Records()
    private val store = PairingStore(records, PlainBox())
    private var answer = PairingCheck.OK
    private val checked = mutableListOf<Pairing>()
    private var paired = 0
    private var unpaired = 0

    @Before
    fun setUp() = Dispatchers.setMain(dispatcher)

    @After
    fun tearDown() = Dispatchers.resetMain()

    private fun viewModel(debug: Boolean = false) =
        PairingViewModel(
            store,
            { checked += it; answer },
            debug,
            dispatcher,
            onPaired = { paired++ },
            onUnpaired = { unpaired++ },
        )

    @Test
    fun `starts unpaired, offers a link, and pairs only after confirming`() {
        val vm = viewModel()
        assertFalse(vm.state.value.loading)
        assertNull(vm.state.value.paired)

        vm.offer(LINK)
        assertEquals("t.example.org", vm.state.value.offered?.host)
        assertNull(records.text)

        vm.confirmOffer()
        val state = vm.state.value
        assertEquals(Pairing("https://t.example.org", TOKEN), state.paired)
        assertNull(state.offered)
        assertEquals(PairingCheck.OK, state.check)
        assertEquals(1, paired)
        assertEquals(Pairing("https://t.example.org", TOKEN), store.load())
    }

    @Test
    fun `dismissing an offer stores nothing`() {
        val vm = viewModel()
        vm.offer(LINK)
        vm.dismissOffer()

        assertNull(vm.state.value.offered)
        assertNull(records.text)
    }

    @Test
    fun `a bad link says why`() {
        val vm = viewModel()
        vm.offer("com.adamcasada.travel:/pair?server=http%3A%2F%2F192.168.1.2&token=$TOKEN")
        assertEquals(Reason.CLEARTEXT, vm.state.value.linkError)

        val debug = viewModel(debug = true)
        debug.offer("com.adamcasada.travel:/pair?server=http%3A%2F%2F192.168.1.2&token=$TOKEN")
        assertNull(debug.state.value.linkError)
        assertEquals("http://192.168.1.2", debug.state.value.offered?.server)
    }

    @Test
    fun `a stored pairing is loaded and checked, and a refused token is shown`() {
        store.save(Pairing("https://t.example.org", TOKEN))
        answer = PairingCheck.REFUSED

        val vm = viewModel()

        assertEquals(PairingCheck.REFUSED, vm.state.value.check)
        assertEquals(1, checked.size)
    }

    @Test
    fun `a link opened while paired asks to replace the pairing`() {
        store.save(Pairing("https://old.example.org", TOKEN))
        val vm = viewModel()

        vm.offer(LINK)
        assertEquals("old.example.org", vm.state.value.paired?.host)
        assertEquals("t.example.org", vm.state.value.offered?.host)
        vm.confirmOffer()
        assertEquals("t.example.org", vm.state.value.paired?.host)
    }

    @Test
    fun `unpairing forgets the pairing and the key`() {
        store.save(Pairing("https://t.example.org", TOKEN))
        val vm = viewModel()

        vm.unpair()

        assertNull(vm.state.value.paired)
        assertNull(records.text)
        assertEquals(1, unpaired)
        assertTrue(vm.state.value.offered == null && vm.state.value.linkError == null)
    }
}
