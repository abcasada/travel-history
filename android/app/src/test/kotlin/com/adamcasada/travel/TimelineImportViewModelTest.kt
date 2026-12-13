package com.adamcasada.travel

import com.adamcasada.travel.core.api.ApiException
import com.adamcasada.travel.core.api.ImportLimits
import com.adamcasada.travel.core.queue.FileOutbox
import com.adamcasada.travel.core.queue.QueueStore
import com.adamcasada.travel.core.queue.QueuedUpload
import com.adamcasada.travel.core.queue.UploadManager
import com.adamcasada.travel.core.queue.UploadQueue
import com.adamcasada.travel.imports.TimelineAccess
import com.adamcasada.travel.imports.TimelineImportViewModel
import com.adamcasada.travel.imports.TimelineMessage
import com.adamcasada.travel.share.SharedFiles
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.io.File
import java.io.InputStream
import kotlin.io.path.createTempDirectory
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

private class Queue : QueueStore {
    var text: String? = null

    override fun read() = text

    override fun write(text: String) {
        this.text = text
    }
}

/** The files the picker could return; records which ones were read. */
private class PickedFiles(val contents: Map<String, ByteArray>) : SharedFiles {
    val opened = mutableListOf<String>()

    override fun displayName(uri: String) = uri.substringAfterLast('/')

    override fun open(uri: String): InputStream? {
        opened += uri
        if (uri.endsWith("/revoked")) throw SecurityException("the grant ended")
        return contents[uri]?.inputStream()
    }
}

/** "Upload a Timeline export" on the paired screen (D-430). */
@OptIn(ExperimentalCoroutinesApi::class)
class TimelineImportViewModelTest {
    private val dispatcher = UnconfinedTestDispatcher()
    private lateinit var dir: File
    private val queue = UploadQueue(Queue())
    private lateinit var manager: UploadManager
    private var limits: ImportLimits? = ImportLimits(maxBytes = 1_000, chunkBytes = 10, kinds = listOf("google_timeline", "gpx"))
    private var unreachable = false
    private var started = 0
    private val export = """{"SYNTHETIC":"generated test data","semanticSegments":[]}""".toByteArray()
    private val files = PickedFiles(
        mapOf(
            "content://docs/Timeline.json" to export,
            "content://docs/report.pdf" to "%PDF-1.7".toByteArray(),
            "content://docs/huge.json" to ByteArray(2_000) { '{'.code.toByte() },
        ),
    )

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        dir = createTempDirectory("timeline-vm").toFile()
        manager = UploadManager(queue, FileOutbox(File(dir, "outbox")))
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
        dir.deleteRecursively()
    }

    private fun viewModel() =
        TimelineImportViewModel(
            manager,
            files,
            { if (unreachable) throw ApiException.ServerError(503) else limits },
            dispatcher,
            start = { started++ },
        )

    private fun outbox() = File(dir, "outbox").list().orEmpty().filterNot { it.endsWith(".part") }

    @Test
    fun `the button appears only when the server allows Timeline uploads`() {
        val vm = viewModel()
        assertEquals(TimelineAccess.UNKNOWN, vm.state.value.access)
        vm.refresh()
        assertEquals(TimelineAccess.ALLOWED, vm.state.value.access)
        assertEquals(1_000, vm.state.value.maxBytes)

        limits = null
        vm.refresh()
        assertEquals(TimelineAccess.NOT_ALLOWED, vm.state.value.access)

        unreachable = true
        vm.refresh()
        assertEquals(TimelineAccess.UNKNOWN, vm.state.value.access)

        unreachable = false
        limits = ImportLimits(1_000, 10)
        vm.refresh()
        vm.reset()
        assertEquals(TimelineAccess.UNKNOWN, vm.state.value.access)
    }

    @Test
    fun `a picked export is copied and queued, and the job started`() {
        val vm = viewModel()
        vm.refresh()

        vm.picked("content://docs/Timeline.json")

        assertEquals(TimelineMessage.QUEUED, vm.state.value.message)
        assertFalse(vm.state.value.copying)
        val item = queue.all().single()
        assertEquals(QueuedUpload.Kind.TIMELINE, item.kind)
        assertEquals("Timeline.json", item.displayName)
        assertEquals(export.size.toLong(), item.size)
        assertEquals(1, started)
        assertEquals(listOf(item.file), outbox())
        // Only the picked file was read.
        assertEquals(listOf("content://docs/Timeline.json"), files.opened)

        vm.dismissMessage()
        assertNull(vm.state.value.message)
    }

    @Test
    fun `nothing is read or queued before the server allows it`() {
        val vm = viewModel()
        vm.picked("content://docs/Timeline.json")
        assertTrue(files.opened.isEmpty())
        assertTrue(queue.all().isEmpty())

        limits = null
        vm.refresh()
        vm.picked("content://docs/Timeline.json")
        assertTrue(files.opened.isEmpty())
    }

    @Test
    fun `a file that can't be an export, a too large one, and an unreadable one say why and leave nothing`() {
        val vm = viewModel()
        vm.refresh()

        vm.picked("content://docs/report.pdf")
        assertEquals(TimelineMessage.NOT_JSON, vm.state.value.message)
        vm.picked("content://docs/huge.json")
        assertEquals(TimelineMessage.TOO_LARGE, vm.state.value.message)
        vm.picked("content://docs/missing.json")
        assertEquals(TimelineMessage.UNREADABLE, vm.state.value.message)
        vm.picked("content://docs/revoked")
        assertEquals(TimelineMessage.UNREADABLE, vm.state.value.message)

        assertTrue(queue.all().isEmpty())
        assertTrue(outbox().isEmpty())
        assertEquals(0, started)
    }
}
