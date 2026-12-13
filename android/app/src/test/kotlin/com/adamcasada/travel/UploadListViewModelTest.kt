package com.adamcasada.travel

import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.QueueStore
import com.adamcasada.travel.core.queue.QueuedUpload.State
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.upload.UploadListViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

private class MemoryStore : QueueStore {
    var text: String? = null

    override fun read() = text

    override fun write(text: String) {
        this.text = text
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class UploadListViewModelTest {
    private val dispatcher = UnconfinedTestDispatcher()
    private lateinit var dir: File
    private lateinit var manager: UploadManager
    private var started = 0
    private var ids = 0

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        dir = createTempDirectory("list-vm-test").toFile()
        manager = UploadManager(UploadQueue(MemoryStore()), FileOutbox(File(dir, "outbox")), newId = { "id-${++ids}" })
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
        dir.deleteRecursively()
    }

    private fun queue(vararg names: String) =
        manager.enqueue(12, names.map { manager.stage(it, ByteArray(10).inputStream()) })

    private fun viewModel() = UploadListViewModel(manager, dispatcher, start = { started++ })

    @Test
    fun `rows follow the queue, including changes from the running job`() {
        val vm = viewModel()
        assertTrue(vm.state.value.rows.isEmpty())

        queue("a.jpg", "b.jpg")
        assertEquals(listOf("a.jpg to trip 12", "b.jpg to trip 12"), vm.state.value.rows.map { it.title })

        manager.queue.update("id-1") { it.copy(state = State.SENDING, sentBytes = 5) }
        assertEquals(50, vm.state.value.rows[0].progress)
    }

    @Test
    fun `retry starts a failed photo again and the runner`() {
        queue("a.jpg")
        manager.queue.update("id-1") { it.copy(state = State.FAILED, failure = "PROCESSING_FAILED") }
        val vm = viewModel()
        assertTrue(vm.state.value.rows[0].canRetry)

        vm.retry("id-1")

        assertEquals(State.QUEUED, manager.queue.get("id-1")!!.state)
        assertEquals(1, started)
        assertFalse(vm.state.value.rows[0].failed)
    }

    @Test
    fun `retrying something that didn't fail starts nothing`() {
        queue("a.jpg")
        val vm = viewModel()

        vm.retry("id-1")

        assertEquals(0, started)
    }

    @Test
    fun `remove deletes the row and its copy, clear drops the added ones`() {
        queue("a.jpg", "b.jpg")
        manager.queue.update("id-2") { it.copy(state = State.DONE) }
        val vm = viewModel()
        assertTrue(vm.state.value.canClear)

        vm.remove("id-1")
        assertEquals(listOf("id-2"), manager.queue.all().map { it.localId })
        assertFalse(File(dir, "outbox/id-1").exists())

        vm.clearDone()
        assertTrue(manager.queue.all().isEmpty())
        assertFalse(vm.state.value.canClear)
    }

    @Test
    fun `it stops listening when it is cleared`() {
        val vm = viewModel()
        val clear = UploadListViewModel::class.java.getDeclaredMethod("onCleared").apply { isAccessible = true }

        clear.invoke(vm)
        queue("a.jpg")

        assertTrue(vm.state.value.rows.isEmpty())
    }
}
