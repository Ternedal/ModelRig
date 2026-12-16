package dk.ternedal.modelrig.data

import android.content.Context
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * U1-S3b: the phone's database as the local side of a sync from the rig. Real SQLite
 * under Robolectric. `conversation.rig_seq` is added in place, without a version bump
 * (like `ref` and `media_jobs`), so the app version before it still opens the file.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ConversationSyncPersistenceTest {
    private lateinit var context: Context
    private lateinit var chatDb: ChatDb
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"

    @Before
    fun setUp() {
        context = RuntimeEnvironment.getApplication()
        context.deleteDatabase("modelrig.db")
        chatDb = ChatDb(context)
    }

    @After
    fun tearDown() {
        chatDb.close()
        context.deleteDatabase("modelrig.db")
    }

    @Test
    fun aConversationFromTheRigIsKeptUnderItsRigIdWithItsMessages() {
        val local = chatDb.syncLocal()
        assertNull(local.byRef(ref))
        val id = local.create(ref, "Ferie", "rig", "qwen")
        assertEquals(id, local.byRef(ref))
        assertEquals(ref, chatDb.conversationRef(id))
        assertEquals(0L, local.rigSeq(id))

        val u = "cccccccc-0000-4000-8000-000000000001"
        val a = "cccccccc-0000-4000-8000-000000000002"
        local.addFromRig(id, listOf(RemoteMessage(1, "user", "Hvor?", "windows", u), RemoteMessage(2, "assistant", "Bornholm", "windows", a)), 2)
        assertEquals(listOf("user" to "Hvor?", "assistant" to "Bornholm"), chatDb.loadMessages(id))
        assertEquals(2L, local.rigSeq(id))
        assertEquals(setOf(u, a), local.clientIds(id))

        // What the phone saves itself carries its client id too.
        val mine = "dddddddd-0000-4000-8000-000000000003"
        chatDb.addMessage(id, "user", "Hvornår?", clientId = mine)
        assertEquals(setOf(u, a, mine), local.clientIds(id))

        // Never backwards, and the database version is unchanged.
        local.addFromRig(id, emptyList(), 1)
        assertEquals(2L, local.rigSeq(id))
        assertEquals(ChatDb.SCHEMA_VERSION, chatDb.readableDatabase.version)
    }
}
