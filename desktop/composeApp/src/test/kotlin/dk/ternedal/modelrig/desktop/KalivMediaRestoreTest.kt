package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopMediaKind
import dk.ternedal.modelrig.desktop.net.DesktopRecentMediaJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.yield
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** #2475 / #2529 review: ownership is re-read around the suspensions; writes are serialized. */
class KalivMediaRestoreTest {
    private val ref = "3f2b8c1e-9a4d-4e6f-8b2a-1c3d5e7f9a0b"
    private val job = DesktopMediaJobRef("a".repeat(31) + "1", DesktopMediaKind.IMAGE)
    private val recent = listOf(DesktopRecentMediaJob(job, ref))

    /** A fake store whose write is serialized and dedupes, like DesktopChatDb.addMissingMediaJobs. */
    private class Store {
        val saved = mutableListOf<DesktopMediaJobRef>()
        private val lock = Mutex()
        var duringWrite: () -> Unit = {}
        suspend fun addMissing(r: List<DesktopRecentMediaJob>): List<DesktopMediaJobRef> = lock.withLock {
            val missing = r.map { it.ref }.filter { it !in saved }
            yield()
            duringWrite()
            saved += missing
            missing
        }
    }

    @Test
    fun contextSwitchDuringTheWriteKeepsTheRowButShowsNothing() = runBlocking {
        var owns = true
        val shown = mutableListOf<List<DesktopMediaJobRef>>()
        val store = Store().apply { duringWrite = { owns = false } } // user opens another conversation mid-write
        val added = KalivMediaRestore.restore({ recent }, { owns }, store::addMissing) { shown += it }
        assertEquals(listOf(job), added)
        assertEquals(listOf(job), store.saved, "saved to its own conversation; appears on the next open")
        assertTrue(shown.isEmpty(), "never shown in the context that took over")
    }

    @Test
    fun contextSwitchDuringTheFetchWritesNothing() = runBlocking {
        var owns = true
        val store = Store()
        val shown = mutableListOf<List<DesktopMediaJobRef>>()
        val added = KalivMediaRestore.restore({ owns = false; recent }, { owns }, store::addMissing) { shown += it }
        assertTrue(added.isEmpty())
        assertTrue(store.saved.isEmpty())
        assertTrue(shown.isEmpty())
    }

    @Test
    fun overlappingRestoresShowAndSaveOnce() = runBlocking {
        val store = Store()
        val shown = mutableListOf<List<DesktopMediaJobRef>>()
        val runs = (1..6).map {
            async { KalivMediaRestore.restore({ yield(); recent }, { true }, store::addMissing) { shown += it } }
        }.awaitAll()
        assertEquals(1, runs.count { it.isNotEmpty() })
        assertEquals(listOf(job), store.saved)
        assertEquals(listOf(listOf(job)), shown)
    }

    @Test
    fun noRigOrEmptyListDoesNothing() = runBlocking {
        val store = Store()
        assertTrue(KalivMediaRestore.restore({ null }, { true }, store::addMissing) { error("no publish") }.isEmpty())
        assertTrue(KalivMediaRestore.restore({ emptyList() }, { true }, store::addMissing) { error("no publish") }.isEmpty())
        assertTrue(store.saved.isEmpty())
    }
}
