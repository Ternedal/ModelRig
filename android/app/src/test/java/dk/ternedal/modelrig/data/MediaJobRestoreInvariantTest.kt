package dk.ternedal.modelrig.data

import android.content.Context
import dk.ternedal.modelrig.net.MediaJobRef
import dk.ternedal.modelrig.net.RecentMediaJob
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors

/**
 * #2475 / #2528 review: one persistence invariant -- a media job is saved at most once per
 * conversation, whether an ordinary turn or a restore writes it first. Real SQLite.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class MediaJobRestoreInvariantTest {
    private lateinit var context: Context
    private lateinit var db: ChatDb
    private fun img(n: Int) = MediaJobRef("a".repeat(31) + n, MediaJobRef.Kind.IMAGE)

    @Before
    fun setUp() {
        context = RuntimeEnvironment.getApplication()
        context.deleteDatabase("modelrig.db")
        db = ChatDb(context)
    }

    @After
    fun tearDown() {
        db.close()
        context.deleteDatabase("modelrig.db")
    }

    @Test
    fun newConversationsGetACanonicalRefThatIsKept() {
        val a = db.newConversation("rig", "m", "a")
        val b = db.newConversation("rig", "m", "b")
        val ref = db.conversationRef(a)!!
        assertTrue(ChatDb.isConversationRef(ref))
        assertEquals(ref, db.conversationRef(a))
        assertFalse(ref == db.conversationRef(b))
        assertEquals(null, db.conversationRef(9999))
    }

    @Test
    fun ordinarySaveAfterRestoreKeepsTextDropsTheDuplicateJob() {
        val c = db.newConversation("rig", "m", "t")
        val ref = db.conversationRef(c)!!
        assertEquals(listOf(img(1)), db.addMissingMediaJobs(c, listOf(RecentMediaJob(img(1), ref))))
        db.addMessage(c, "assistant", "Her er det.", listOf(img(1), img(2)))
        db.addMessage(c, "assistant", "", listOf(img(2))) // nothing new, no text: not written
        val rows = db.loadMessagesWithMedia(c)
        assertEquals(2, rows.size)
        assertEquals("Her er det.", rows[1].content)
        assertEquals(listOf(img(2)), rows[1].mediaJobs)
        assertTrue(db.addMissingMediaJobs(c, listOf(RecentMediaJob(img(2), ref))).isEmpty())
    }

    @Test
    fun ordinaryPersistenceAndRestoreRacingSaveAJobOnce() {
        repeat(20) { round ->
            val c = db.newConversation("rig", "m", "t$round")
            val ref = db.conversationRef(c)!!
            val job = img(round % 9 + 1)
            val pool = Executors.newFixedThreadPool(3)
            try {
                val start = CountDownLatch(1)
                val tasks = listOf(
                    pool.submit { start.await(); db.addMessage(c, "assistant", "Billedet er på vej.", listOf(job)) },
                    pool.submit { start.await(); db.addMissingMediaJobs(c, listOf(RecentMediaJob(job, ref))) },
                    pool.submit { start.await(); db.addMissingMediaJobs(c, listOf(RecentMediaJob(job, ref))) },
                )
                start.countDown()
                tasks.forEach { it.get() }
            } finally {
                pool.shutdown()
            }
            val rows = db.loadMessagesWithMedia(c)
            assertEquals("round $round", 1, rows.count { r -> r.mediaJobs.any { it.jobId == job.jobId } })
            assertTrue("round $round", rows.any { it.content == "Billedet er på vej." })
            assertFalse("round $round", rows.any { it.content.isEmpty() && it.mediaJobs.isEmpty() })
        }
    }
}
