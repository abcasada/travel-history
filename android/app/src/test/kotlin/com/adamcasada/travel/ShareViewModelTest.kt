package com.adamcasada.travel

import com.adamcasada.travel.core.api.ApiException
import com.adamcasada.travel.core.api.CompanionTrip
import com.adamcasada.travel.core.pairing.RecordStore
import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.QueueStore
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.core.share.ShareRequest
import com.adamcasada.travel.core.share.SharedItem
import com.adamcasada.travel.core.share.TripChoice
import com.adamcasada.travel.core.share.TripField
import com.adamcasada.travel.core.share.TypedReason
import com.adamcasada.travel.core.text.Sentences
import com.adamcasada.travel.share.SharePhase
import com.adamcasada.travel.share.SharedFiles
import com.adamcasada.travel.share.ShareViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.time.LocalDate
import kotlin.io.path.createTempDirectory
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

private class MemoryQueue : QueueStore {
    var text: String? = null

    override fun read() = text

    override fun write(text: String) {
        this.text = text
    }
}

private class Remembered : RecordStore {
    var text: String? = null

    override fun read() = text

    override fun write(text: String) {
        this.text = text
    }

    override fun clear() {
        text = null
    }
}

private class FakeFiles(val contents: MutableMap<String, ByteArray>) : SharedFiles {
    override fun displayName(uri: String) = "name-of-" + uri.substringAfterLast('/') + ".jpg"

    override fun open(uri: String): InputStream? {
        if (uri.endsWith("/denied")) throw SecurityException("the grant ended")
        if (uri.endsWith("/broken")) {
            return object : InputStream() {
                override fun read(): Int = throw IOException("read failed")
            }
        }
        return contents[uri]?.inputStream()
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class ShareViewModelTest {
    private val dispatcher = UnconfinedTestDispatcher()
    private lateinit var dir: File
    private lateinit var outbox: FileOutbox
    private val queue = UploadQueue(MemoryQueue())
    private val remembered = Remembered()
    private var started = 0
    private val files = FakeFiles(
        mutableMapOf("content://m/1" to ByteArray(30) { 1 }, "content://m/2" to ByteArray(12) { 2 }),
    )
    private var ids = 0

    /** The server's trip list; by default a pairing made before it existed (403). */
    private var trips: () -> List<CompanionTrip> = { throw ApiException.Rejected(403, "pair it again") }
    private val today = LocalDate.of(2026, 3, 10)

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        dir = createTempDirectory("share-vm-test").toFile()
        outbox = FileOutbox(File(dir, "outbox"))
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
        dir.deleteRecursively()
    }

    private fun viewModel() = ShareViewModel(
        UploadManager(queue, outbox, clock = { 1_000L }, newId = { "id-${++ids}" }),
        files,
        remembered,
        dispatcher,
        { trips() },
        start = { started++ },
        today = { today },
    )

    private fun request(vararg uris: String) =
        ShareRequest.from(ShareRequest.ACTION_SEND_MULTIPLE, "image/*", uris.map { SharedItem(it, "image/jpeg") })!!

    @Test
    fun `a share is copied at once and waits for the trip`() {
        val vm = viewModel()

        vm.offer(request("content://m/1", "content://m/2"))

        val state = vm.state.value
        assertEquals(SharePhase.READY, state.phase)
        assertEquals(listOf("name-of-1.jpg", "name-of-2.jpg"), state.staged.map { it.displayName })
        assertEquals(setOf("id-1", "id-2"), outbox.names().toSet())
        assertTrue(queue.all().isEmpty())
        assertEquals(0, started)
    }

    @Test
    fun `files that can't be read are counted and left out`() {
        val vm = viewModel()

        vm.offer(request("content://m/1", "content://m/gone", "content://m/denied", "content://m/broken"))

        val state = vm.state.value
        assertEquals(1, state.staged.size)
        assertEquals(3, state.unreadable)
        assertEquals(listOf("id-1"), outbox.names().filter { !it.endsWith(".part") })
        assertTrue(outbox.names().none { it.endsWith(".part") })
    }

    @Test
    fun `a typed trip number queues the photos and starts the runner`() = runTest {
        val vm = viewModel()
        vm.offer(request("content://m/1", "content://m/2"))

        vm.setTrip("https://travel.example.org/app/trips/12")
        vm.confirm()

        assertEquals(2, queue.all().size)
        assertTrue(queue.all().all { it.tripId == 12L && it.state == State.QUEUED })
        assertEquals(1, started)
        assertEquals("12", remembered.text)
        assertEquals(SharePhase.NONE, vm.state.value.phase)
        assertEquals(2, vm.queued.first())
    }

    @Test
    fun `a bad trip number keeps the photos and asks again`() {
        val vm = viewModel()
        vm.offer(request("content://m/1"))

        vm.setTrip("twelve")
        vm.confirm()

        assertTrue(vm.state.value.tripInvalid)
        assertEquals(SharePhase.READY, vm.state.value.phase)
        assertTrue(queue.all().isEmpty())
        assertEquals(0, started)

        vm.setTrip("12")
        assertFalse(vm.state.value.tripInvalid)
    }

    @Test
    fun `the last trip is offered again`() {
        remembered.text = "7"
        val vm = viewModel()

        vm.offer(request("content://m/1"))

        assertEquals("7", vm.state.value.tripText)
    }

    @Test
    fun `cancelling deletes the copies`() {
        val vm = viewModel()
        vm.offer(request("content://m/1", "content://m/2"))

        vm.cancel()

        assertEquals(SharePhase.NONE, vm.state.value.phase)
        assertTrue(outbox.names().isEmpty())
        assertTrue(queue.all().isEmpty())
    }

    @Test
    fun `a second share replaces the first and deletes its copies`() {
        val vm = viewModel()
        vm.offer(request("content://m/1"))

        vm.offer(request("content://m/2"))

        assertEquals(listOf("name-of-2.jpg"), vm.state.value.staged.map { it.displayName })
        assertEquals(listOf("id-2"), outbox.names())
    }

    @Test
    fun `confirming with nothing staged does nothing`() {
        val vm = viewModel()
        vm.offer(request("content://m/gone"))

        vm.setTrip("12")
        vm.confirm()

        assertTrue(queue.all().isEmpty())
        assertEquals(0, started)
        assertEquals(SharePhase.READY, vm.state.value.phase)
    }

    // --- The trip list (D-390) ---------------------------------------------------------------

    private val iceland = CompanionTrip(31, "Synthetic Iceland", "2026-03-08", "2026-03-12")
    private val lakes = CompanionTrip(12, "Synthetic lakes", "2026-02-01", "2026-02-03")

    @Test
    fun `a pairing made before the list keeps the typed number and says why`() {
        val vm = viewModel()
        vm.offer(request("content://m/1"))

        assertEquals(TripField.Typed(TypedReason.PAIRED_BEFORE_LIST), vm.state.value.trip)
    }

    @Test
    fun `the list preselects a trip in progress and queues the picked trip with its title`() = runTest {
        trips = { listOf(iceland, lakes) }
        val vm = viewModel()
        vm.offer(request("content://m/1", "content://m/2"))

        val field = vm.state.value.trip as TripField.Choose
        assertEquals(listOf(TripChoice(31, "Synthetic Iceland", "8–12 Mar 2026"), TripChoice(12, "Synthetic lakes", "1–3 Feb 2026")), field.trips)
        assertEquals(31L, field.selected)

        vm.choose(12)
        vm.confirm()

        assertTrue(queue.all().all { it.tripId == 12L && it.tripTitle == "Synthetic lakes" })
        assertEquals("“Synthetic lakes”", Sentences.trip(queue.all().first()))
        assertEquals("12", remembered.text)
        assertEquals(1, started)
    }

    @Test
    fun `the last trip is preselected when it is in the list`() {
        remembered.text = "12"
        trips = { listOf(iceland, lakes) }
        val vm = viewModel()
        vm.offer(request("content://m/1"))

        assertEquals(12L, (vm.state.value.trip as TripField.Choose).selected)
    }

    @Test
    fun `nothing is chosen for the person when no trip is in progress`() {
        trips = { listOf(lakes) }
        val vm = viewModel()
        vm.offer(request("content://m/1"))

        assertEquals(null, (vm.state.value.trip as TripField.Choose).selected)
        vm.confirm()
        assertTrue(vm.state.value.tripInvalid)
        assertTrue(queue.all().isEmpty())
        vm.choose(999) // not in the list: ignored
        assertEquals(null, (vm.state.value.trip as TripField.Choose).selected)
    }

    @Test
    fun `another trip can be typed by number from the list`() {
        trips = { listOf(iceland) }
        val vm = viewModel()
        vm.offer(request("content://m/1"))

        vm.typeNumber()
        assertEquals(TripField.Typed(TypedReason.CHOSEN), vm.state.value.trip)
        vm.setTrip("77")
        vm.confirm()

        assertTrue(queue.all().all { it.tripId == 77L && it.tripTitle == "" })
    }

    @Test
    fun `an empty list or a failed load falls back to the typed number`() {
        trips = { emptyList() }
        val empty = viewModel()
        empty.offer(request("content://m/1"))
        assertEquals(TripField.Typed(TypedReason.NO_TRIPS), empty.state.value.trip)

        trips = { throw ApiException.Network(IOException("offline")) }
        val offline = viewModel()
        offline.offer(request("content://m/2"))
        assertEquals(TripField.Typed(TypedReason.UNAVAILABLE), offline.state.value.trip)
    }
}
