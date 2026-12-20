package dk.ternedal.modelrig.desktop.data

import dk.ternedal.modelrig.desktop.net.DesktopMediaContract
import dk.ternedal.modelrig.desktop.net.DesktopMediaException
import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopMediaKind
import dk.ternedal.modelrig.desktop.net.DesktopRecentMediaJob
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.io.File
import java.nio.file.Files
import java.nio.file.Path
import java.sql.DriverManager
import kotlin.io.path.deleteIfExists
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

/** #2475 on the desktop: a rig-facing conversation ref, and reconcile against `/recent`. */
class DesktopMediaConversationRefTest {
    private val refA = "3f2b8c1e-9a4d-4e6f-8b2a-1c3d5e7f9a0b"
    private val refB = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    private fun id(n: Int) = "a".repeat(31) + n
    private fun img(n: Int) = DesktopMediaJobRef(id(n), DesktopMediaKind.IMAGE)

    private fun withPath(block: (Path) -> Unit) {
        val path = Files.createTempFile("kaliv-ref", ".db")
        try { block(path) } finally { path.deleteIfExists() }
    }

    @Test
    fun newConversationsGetADistinctCanonicalRefThatIsKept() {
        withPath { path ->
            DesktopChatDb(path.toString()).use { db ->
                val a = db.newConversation("tools", "m", "a")
                val b = db.newConversation("tools", "m", "b")
                val refA = db.conversationRef(a)!!
                assertTrue(DesktopChatDb.isConversationRef(refA))
                assertEquals(refA, db.conversationRef(a), "minted once, kept")
                assertNotEquals(refA, db.conversationRef(b))
                assertEquals(null, db.conversationRef(9999), "a gone conversation has none")
            }
        }
    }

    @Test
    fun anExistingDatabaseGainsTheColumnAndOldRowsGetARefLazily() {
        withPath { path ->
            DriverManager.getConnection("jdbc:sqlite:$path").use { c ->
                c.createStatement().use { st ->
                    st.execute("""CREATE TABLE conversation(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL, model TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)""")
                    st.execute("INSERT INTO conversation(source, created_at, updated_at) VALUES ('tools', 1, 1)")
                }
            }
            DesktopChatDb(path.toString()).use { db ->
                val ref = db.conversationRef(1)
                assertTrue(DesktopChatDb.isConversationRef(ref))
                assertEquals(ref, db.conversationRef(1))
            }
        }
    }

    @Test
    fun refFormat() {
        repeat(20) { assertTrue(DesktopChatDb.isConversationRef(DesktopChatDb.newConversationRef())) }
        listOf("5", "", null, refA.uppercase(), "{$refA}", refA.replace("-", "")).forEach {
            assertFalse(DesktopChatDb.isConversationRef(it), "'$it'")
        }
    }

    private fun entry(jobId: String, kind: String? = "image", ref: String? = refA) = JsonObject(
        mapOf(
            "schema" to JsonPrimitive("kaliv-media-job/v1"), "id" to JsonPrimitive(jobId),
            "state" to JsonPrimitive("queued"), "profile_id" to JsonPrimitive("sdxl-a"),
            "asset_id" to JsonNull, "asset_url" to JsonNull, "error" to JsonNull,
            "cancel_requested" to JsonPrimitive(false), "created" to JsonPrimitive(1.0), "updated" to JsonPrimitive(1.0),
            "kind" to (kind?.let(::JsonPrimitive) ?: JsonNull),
            "conversation_ref" to (ref?.let(::JsonPrimitive) ?: JsonNull),
        ),
    )

    private fun list(vararg e: JsonObject) =
        JsonObject(mapOf("schema" to JsonPrimitive(DesktopMediaContract.LIST_SCHEMA), "jobs" to JsonArray(e.toList()))).toString()

    @Test
    fun parsesRefsAndSkipsWhatItCannotPlace() {
        val parsed = DesktopMediaContract.parseRecent(
            list(
                entry(id(1)), entry(id(2), kind = "video", ref = refB), entry(id(3), ref = null),
                entry(id(4), ref = "5"), entry(id(5), ref = refA.uppercase()),
                entry(id(6), kind = null), entry(id(7), kind = "audio"), entry("not-a-job"),
            ),
        )
        assertEquals(
            listOf(
                DesktopRecentMediaJob(img(1), refA),
                DesktopRecentMediaJob(DesktopMediaJobRef(id(2), DesktopMediaKind.VIDEO), refB),
                DesktopRecentMediaJob(img(3), null), DesktopRecentMediaJob(img(4), null), DesktopRecentMediaJob(img(5), null),
            ),
            parsed,
        )
        assertFailsWith<DesktopMediaException> { DesktopMediaContract.parseRecent("""{"schema":"x","jobs":[]}""") }
        assertFailsWith<DesktopMediaException> { DesktopMediaContract.parseRecent("""{"schema":"${DesktopMediaContract.LIST_SCHEMA}"}""") }
    }

    @Test
    fun missingIsOnlyThisConversationsUnknownJobsOldestFirst() {
        val recent = listOf(
            DesktopRecentMediaJob(img(4), refA), DesktopRecentMediaJob(img(3), refB),
            DesktopRecentMediaJob(img(2), refA), DesktopRecentMediaJob(img(1), refA), DesktopRecentMediaJob(img(5), null),
        )
        assertEquals(listOf(img(1), img(4)), DesktopMediaContract.missingFor(recent, refA, setOf(id(2))))
        assertEquals(listOf(img(3)), DesktopMediaContract.missingFor(recent, refB, emptySet()))
        assertTrue(DesktopMediaContract.missingFor(recent, null, emptySet()).isEmpty())
    }

    @Test
    fun mediaJobIdsAreWhatTheConversationShows() {
        withPath { path ->
            DesktopChatDb(path.toString()).use { db ->
                val c = db.newConversation("tools", "m", "t")
                db.addMessage(c, "assistant", "x", DesktopMediaContract.encodeRefs(listOf(img(1), img(2))))
                db.addMessage(c, "assistant", "y")
                assertEquals(setOf(id(1), id(2)), db.mediaJobIds(c))
            }
        }
    }

    /** Two restores racing on the same conversation save each job exactly once. */
    @Test
    fun overlappingRestoresNeverSaveAJobTwice() {
        withPath { path ->
            DesktopChatDb(path.toString()).use { db ->
                val c = db.newConversation("tools", "m", "t")
                val ref = db.conversationRef(c)!!
                val recent = (5 downTo 1).map { DesktopRecentMediaJob(img(it), ref) } // newest first, as the rig lists
                val pool = java.util.concurrent.Executors.newFixedThreadPool(8)
                try {
                    val start = java.util.concurrent.CountDownLatch(1)
                    val results = (1..8).map { pool.submit<List<DesktopMediaJobRef>> { start.await(); db.addMissingMediaJobs(c, recent) } }
                    start.countDown()
                    val saved = results.map { it.get() }
                    assertEquals(1, saved.count { it.isNotEmpty() }, "exactly one restore saves")
                    assertEquals((1..5).map { img(it) }, saved.first { it.isNotEmpty() })
                } finally {
                    pool.shutdown()
                }
                val rows = db.loadMessages(c).filter { it.mediaJobs.isNotEmpty() }
                assertEquals(1, rows.size)
                assertEquals(setOf(id(1), id(2), id(3), id(4), id(5)), db.mediaJobIds(c))
                assertTrue(db.addMissingMediaJobs(c, recent).isEmpty(), "a later restore finds nothing missing")
                assertTrue(db.addMissingMediaJobs(9999, recent).isEmpty(), "a gone conversation gets nothing")
            }
        }
    }

    /**
     * #2529 review: the invariant is shared -- an ordinary turn saving its media and a restore
     * of the same job race on one conversation; whichever writes first, the job is saved once
     * and the turn's text is kept.
     */
    @Test
    fun ordinaryPersistenceAndRestoreRacingSaveAJobOnce() {
        withPath { path ->
            DesktopChatDb(path.toString()).use { db ->
                repeat(25) { round ->
                    val c = db.newConversation("tools", "m", "t$round")
                    val ref = db.conversationRef(c)!!
                    val job = img(round % 9 + 1)
                    val recent = listOf(DesktopRecentMediaJob(job, ref))
                    val pool = java.util.concurrent.Executors.newFixedThreadPool(4)
                    try {
                        val start = java.util.concurrent.CountDownLatch(1)
                        val tasks = listOf(
                            pool.submit { start.await(); db.addMessage(c, "assistant", "Billedet er på vej.", DesktopMediaContract.encodeRefs(listOf(job))) },
                            pool.submit { start.await(); db.addMissingMediaJobs(c, recent) },
                            pool.submit { start.await(); db.addMissingMediaJobs(c, recent) },
                        )
                        start.countDown()
                        tasks.forEach { it.get() }
                    } finally {
                        pool.shutdown()
                    }
                    val rows = db.loadMessages(c)
                    val withJob = rows.filter { DesktopMediaContract.decodeRefs(it.mediaJobs).any { r -> r.jobId == job.jobId } }
                    assertEquals(1, withJob.size, "round $round: the job is saved exactly once")
                    assertTrue(rows.any { it.content == "Billedet er på vej." }, "round $round: the turn's text is kept")
                    assertFalse(rows.any { it.content.isEmpty() && it.mediaJobs.isEmpty() }, "round $round: no empty row")
                }
            }
        }
    }

    @Test
    fun ordinarySaveAfterRestoreKeepsTextDropsTheDuplicateJob() {
        withPath { path ->
            DesktopChatDb(path.toString()).use { db ->
                val c = db.newConversation("tools", "m", "t")
                val ref = db.conversationRef(c)!!
                assertEquals(listOf(img(1)), db.addMissingMediaJobs(c, listOf(DesktopRecentMediaJob(img(1), ref))))
                db.addMessage(c, "assistant", "Her er det.", DesktopMediaContract.encodeRefs(listOf(img(1), img(2))))
                db.addMessage(c, "assistant", "", DesktopMediaContract.encodeRefs(listOf(img(2))))  // nothing new, no text: not written
                val rows = db.loadMessages(c)
                assertEquals(2, rows.size)
                assertEquals(listOf(img(2)), DesktopMediaContract.decodeRefs(rows[1].mediaJobs))
                assertEquals("Her er det.", rows[1].content)
            }
        }
    }

    /** App.kt sends the ref and restores through KalivMediaRestore with epoch-bound ownership and the serialized write. */
    @Test
    fun appWiring() {
        val src = File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        // U1-S3f-2: the record follows the conversation's id on the same call.
        assertTrue(src.contains("conversationImageJobs = pictureJobs, conversationId = convRef, record = record)"))
        val fn = src.substring(src.indexOf("suspend fun restoreMissingMedia(id: Long)")).let { it.substring(0, it.indexOf("\n        }\n")) }
        assertTrue(fn.contains("val epoch = conversationPublicationEpoch.capture()"))
        assertTrue(fn.contains("KalivMediaRestore.restore("))
        assertTrue(fn.contains("conversationPublicationEpoch.mayPublish(epoch) && convId == id &&"))
        assertTrue(fn.contains("presentConversationBrowser(busy, pendingCard != null).contextMutationEnabled"))
        assertTrue(fn.contains("db.addMissingMediaJobs(id, recent)"))
        assertFalse(fn.contains("db.addMessage("), "no unserialized write")
        assertEquals(2, Regex("""restoreMissingMedia\((latest|id)\)""").findAll(src).count(), "startup and open")
    }
}
