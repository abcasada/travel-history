package com.adamcasada.travel

import com.adamcasada.travel.core.pairing.RecordStore
import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.QueueStore
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.core.share.ShareRequest
import com.adamcasada.travel.core.share.SharedItem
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
        start = { started++ },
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
}
