package dk.ternedal.modelrig.data

import dk.ternedal.modelrig.net.ConversationClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** U1-S3e: a finished voice turn is saved under the ids the rig records it with (real SQLite). */
@RunWith(RobolectricTestRunner::class)
class VoiceTurnIdsTest {
    private lateinit var db: ChatDb
    private val u = "11111111-2222-4333-8444-555555555555"

    @Before
    fun setUp() {
        val context = RuntimeEnvironment.getApplication()
        context.deleteDatabase("modelrig.db")
        db = ChatDb(context)
    }

    @After
    fun tearDown() = db.close()

    private fun ids(conv: Long): List<Pair<String?, String>> =
        db.readableDatabase.rawQuery("SELECT client_id, content FROM message WHERE conv_id=? ORDER BY id", arrayOf(conv.toString())).use { c ->
            buildList { while (c.moveToNext()) add((if (c.isNull(0)) null else c.getString(0)) to c.getString(1)) }
        }

    @Test
    fun theTranscriptAndReplyCarryTheTurnsIds() {
        val conv = db.newConversation("rig", "m", "tale")
        db.addCompletedVoiceTurn(conv, "Hej", "Goddag!", userMessageId = u)
        assertEquals(listOf<Pair<String?, String>>(u to "Hej", ConversationClient.replyMessageId(u) to "Goddag!"), ids(conv))
    }

    @Test
    fun aMessageTheSyncAlreadyBroughtIsKept() {
        val conv = db.newConversation("rig", "m", "tale")
        db.addMessage(conv, "user", "Hej", clientId = u)
        db.addCompletedVoiceTurn(conv, "Hej", "Goddag!", userMessageId = u)
        assertEquals(listOf<Pair<String?, String>>(u to "Hej", ConversationClient.replyMessageId(u) to "Goddag!"), ids(conv))
    }

    @Test
    fun anUnrecordedTurnIsSavedAsBefore() {
        val conv = db.newConversation("rig", "m", "tale")
        db.addCompletedVoiceTurn(conv, "Hej", "Goddag!")
        assertEquals(listOf<Pair<String?, String>>(null to "Hej", null to "Goddag!"), ids(conv).map { (id, c) -> id?.takeIf { it.isNotEmpty() } to c })
    }
}
