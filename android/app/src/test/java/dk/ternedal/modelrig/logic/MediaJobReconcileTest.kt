package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.net.MediaJobContract
import dk.ternedal.modelrig.net.MediaJobException
import dk.ternedal.modelrig.net.MediaJobRef
import dk.ternedal.modelrig.net.RecentMediaJob
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import kotlinx.coroutines.async
import kotlinx.coroutines.sync.withLock
import org.junit.Test
import java.io.File

/** #2475: put a job back in the conversation that queued it after the app died before its save. */
class MediaJobReconcileTest {
    private val refA = "3f2b8c1e-9a4d-4e6f-8b2a-1c3d5e7f9a0b"
    private val refB = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    private fun id(n: Int) = n.toString().padStart(32, '0').replace('0', 'a').take(31) + (n % 10)
    private fun img(n: Int) = MediaJobRef(id(n), MediaJobRef.Kind.IMAGE)

    private fun entry(jobId: String, kind: Any? = "image", ref: Any? = refA, state: String = "queued") = JSONObject().apply {
        put("schema", "kaliv-media-job/v1")
        put("id", jobId)
        put("state", state)
        put("profile_id", "sdxl-a")
        put("asset_id", JSONObject.NULL)
        put("asset_url", JSONObject.NULL)
        put("error", JSONObject.NULL)
        put("cancel_requested", false)
        put("created", 1.0)
        put("updated", 1.0)
        put("kind", kind ?: JSONObject.NULL)
        put("conversation_ref", ref ?: JSONObject.NULL)
    }

    private fun list(vararg entries: JSONObject) =
        JSONObject().put("schema", MediaJobContract.LIST_SCHEMA).put("jobs", JSONArray(entries.toList())).toString()

    @Test
    fun parsesRefsAndSkipsWhatItCannotPlace() {
        val parsed = MediaJobContract.parseRecent(
            list(
                entry(id(1)),
                entry(id(2), kind = "video", ref = refB),
                entry(id(3), ref = null),
                entry(id(4), ref = "5"),                 // a local row number is never a ref
                entry(id(5), ref = refA.uppercase()),    // not canonical
                entry(id(6), kind = null),               // profile gone: kind unknown -> skipped
                entry(id(7), kind = "audio"),
                entry("not-a-job-id"),
            ),
        )
        assertEquals(
            listOf(
                RecentMediaJob(img(1), refA),
                RecentMediaJob(MediaJobRef(id(2), MediaJobRef.Kind.VIDEO), refB),
                RecentMediaJob(img(3), null),
                RecentMediaJob(img(4), null),
                RecentMediaJob(img(5), null),
            ),
            parsed,
        )
    }

    @Test
    fun anotherSchemaIsRefusedWhole() {
        assertThrows(MediaJobException::class.java) {
            MediaJobContract.parseRecent(JSONObject().put("schema", "x").put("jobs", JSONArray()).toString())
        }
        assertThrows(MediaJobException::class.java) {
            MediaJobContract.parseRecent(JSONObject().put("schema", MediaJobContract.LIST_SCHEMA).toString())
        }
    }

    @Test
    fun missingIsOnlyThisConversationsUnknownJobsOldestFirst() {
        val recent = listOf( // newest first, as the rig lists them
            RecentMediaJob(img(4), refA),
            RecentMediaJob(img(3), refB),
            RecentMediaJob(img(2), refA),
            RecentMediaJob(img(1), refA),
            RecentMediaJob(img(5), null),
        )
        assertEquals(listOf(img(1), img(4)), MediaJobReconcile.missing(recent, refA, known = setOf(id(2))))
        assertEquals(listOf(img(3)), MediaJobReconcile.missing(recent, refB, known = emptySet()))
        assertTrue(MediaJobReconcile.missing(recent, null, emptySet()).isEmpty())
        assertTrue(MediaJobReconcile.missing(recent, "", emptySet()).isEmpty())
        assertTrue("all known: nothing to add", MediaJobReconcile.missing(recent, refA, setOf(id(1), id(2), id(4))).isEmpty())
    }

    @Test
    fun neverWhileSomethingIsInFlight() {
        assertTrue(MediaJobReconcile.mayRun(turnInFlight = false, decisionInFlight = false))
        assertFalse(MediaJobReconcile.mayRun(turnInFlight = true, decisionInFlight = false))
        assertFalse(MediaJobReconcile.mayRun(turnInFlight = false, decisionInFlight = true))
    }

    @Test
    fun conversationRefsAreCanonicalUuids() {
        repeat(20) { assertTrue(ChatDb.isConversationRef(ChatDb.newConversationRef())) }
        assertTrue(ChatDb.isConversationRef(refA))
        listOf("5", "", null, refA.uppercase(), "{$refA}", refA.replace("-", "")).forEach {
            assertFalse("'$it'", ChatDb.isConversationRef(it))
        }
    }

    // ---- the restore (#2529 review, mirrored here) ----------------------------------

    /** A fake store whose write is serialized and dedupes, like ChatDb.addMissingMediaJobs. */
    private class Store {
        val saved = mutableListOf<MediaJobRef>()
        private val lock = kotlinx.coroutines.sync.Mutex()
        var duringWrite: () -> Unit = {}
        suspend fun addMissing(r: List<RecentMediaJob>): List<MediaJobRef> = lock.withLock {
            val missing = r.map { it.ref }.filter { it !in saved }
            kotlinx.coroutines.yield()
            duringWrite()
            saved += missing
            missing
        }
    }

    private val recentA = listOf(RecentMediaJob(img(1), refA))

    @Test
    fun conversationSwitchDuringTheWriteKeepsTheRowButShowsNothing() = kotlinx.coroutines.runBlocking {
        var owns = true
        val shown = mutableListOf<List<MediaJobRef>>()
        val store = Store().apply { duringWrite = { owns = false } }
        val added = MediaJobReconcile.restore({ recentA }, { owns }, store::addMissing) { shown += it }
        assertEquals(listOf(img(1)), added)
        assertEquals(listOf(img(1)), store.saved)
        assertTrue(shown.isEmpty())
    }

    @Test
    fun conversationSwitchDuringTheFetchWritesNothing() = kotlinx.coroutines.runBlocking {
        var owns = true
        val store = Store()
        val added = MediaJobReconcile.restore({ owns = false; recentA }, { owns }, store::addMissing) { error("no publish") }
        assertTrue(added.isEmpty())
        assertTrue(store.saved.isEmpty())
    }

    @Test
    fun overlappingRestoresShowAndSaveOnce() = kotlinx.coroutines.runBlocking {
        val store = Store()
        val shown = mutableListOf<List<MediaJobRef>>()
        val runs = (1..6).map {
            async { MediaJobReconcile.restore({ kotlinx.coroutines.yield(); recentA }, { true }, store::addMissing) { shown += it } }
        }.map { it.await() }
        assertEquals(1, runs.count { it.isNotEmpty() })
        assertEquals(listOf(img(1)), store.saved)
        assertEquals(listOf(listOf(img(1))), shown)
    }

    /** AppUi sends the ref (never the row id) and restores through the serialized write with re-read ownership. */
    @Test
    fun appUiWiring() {
        val src = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertEquals("both tools turns send the conversation ref", 2, Regex("""conversationId = convRef,""").findAll(src).count())
        val open = src.substring(src.indexOf("LaunchedEffect(openConvId, openAttempt)"))
            .let { it.substring(0, it.indexOf("val onSend: () -> Unit")) }
        assertTrue(open.contains("MediaJobReconcile.restore("))
        assertTrue(open.contains("convId == ownerConv && dk.ternedal.modelrig.logic.MediaJobReconcile.mayRun(busy, toolInFlightFor != null)"))
        assertTrue(open.contains("db.addMissingMediaJobs(ownerConv, recent)"))
        assertFalse("no unserialized write", open.contains("db.addMessage(ownerConv"))
    }
}
