package dk.ternedal.modelrig.data

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.logic.CloudAnswer
import dk.ternedal.modelrig.logic.LocalSave
import dk.ternedal.modelrig.logic.ReopenRetry
import dk.ternedal.modelrig.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** U5-V5c: which answers the cloud wrote is still known when the conversation is opened again. */
@RunWith(RobolectricTestRunner::class)
class CloudMarkPersistenceTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var db: ChatDb
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"
    private val reply = "cccccccc-0000-4000-8000-000000000002"
    private val chosen = CloudAnswer("gpt-oss:120b-cloud", fallback = false)
    private val fellBack = CloudAnswer("kimi:c", fallback = true)

    @Before fun open() { context.deleteDatabase("modelrig.db"); db = ChatDb(context) }
    @After fun close() { db.close(); context.deleteDatabase("modelrig.db") }

    private fun marks(id: Long) =
        ReopenRetry.restore(db.loadMessagesWithMedia(id), busy = false, rigDeleted = false) { it }.map { it.cloud }

    private fun save(id: Long, text: String, cloud: CloudAnswer?, clientId: String? = null, note: String? = null) =
        assertEquals(LocalSave.Outcome.STORED, db.addReplyAndNote(id, text, emptyList(), clientId, false, note, cloud))

    @Test
    fun theMarkComesBackWithTheAnswerAndOnlyThere() {
        val id = db.newConversation("cloud", "m", "t")
        db.addMessage(id, "user", "Hej")
        save(id, "Fra cloud", chosen, note = "Telefonens linje")
        save(id, "Fra reserven", fellBack)
        save(id, "Fra riggen", null)
        db.close(); db = ChatDb(context)
        assertEquals(listOf(null, chosen, null, fellBack, null), marks(id))
    }

    /** The rig may have finished a turn that fell back here: its own words are not the cloud's. */
    @Test
    fun theMarkFollowsTheWordsWhenTheRigReplacesThem() {
        val sync = db.syncLocal()
        val conv = RemoteConversation(ref, "t", "rig", "qwen", 0)
        fun fromRig(seq: Long, text: String) = sync.applyFromRig(conv, "rig-a", listOf(RemoteMessage(seq, "assistant", text, "windows", reply)), seq)
        fromRig(1, "Riggens svar")
        val id = db.readableDatabase.rawQuery("SELECT id FROM conversation WHERE ref=?", arrayOf(ref)).use { it.moveToFirst(); it.getLong(0) }
        save(id, "Reservens svar", fellBack, clientId = reply)
        assertEquals("the rig's words stay, unmarked", listOf(null), marks(id))
        save(id, "Riggens svar", fellBack, clientId = reply)
        assertEquals("the same words, recorded from here", listOf(fellBack), marks(id))
        fromRig(2, "Riggens svar")
        assertEquals("the same words again", listOf(fellBack), marks(id))
        fromRig(3, "Riggens nye svar")
        assertEquals(listOf(null), marks(id))
    }

    /** The list's icon: a conversation begun on the rig is not "the rig's" once the cloud has answered in it. */
    @Test
    fun theConversationListKnowsThatTheCloudAnswered() {
        val rigOnly = db.newConversation("rig", "m", "a")
        save(rigOnly, "Fra riggen", null)
        val mixed = db.newConversation("rig", "m", "b")
        save(mixed, "Fra riggen", null)
        save(mixed, "Fra reserven", fellBack)
        val empty = db.newConversation("rig", "m", "c")
        assertEquals(mapOf(rigOnly to false, mixed to true, empty to false), db.listConversations().associate { it.id to it.cloudAnswered })
        assertEquals(true, db.conversationMeta(mixed)!!.cloudAnswered)
        assertEquals("the source stays what it began with", "rig", db.conversationMeta(mixed)!!.source)
    }

    /** A database from before the column opens, and its answers claim nothing. */
    @Test
    fun anOlderDatabaseOpensWithoutMarks() {
        val id = db.newConversation("cloud", "m", "t")
        save(id, "Gammelt svar", chosen)
        db.close()
        SQLiteDatabase.openDatabase(context.getDatabasePath("modelrig.db").path, null, SQLiteDatabase.OPEN_READWRITE).use {
            it.execSQL("CREATE TABLE m2 AS SELECT id, conv_id, role, content, created_at, media_jobs, client_id, provisional, repeatable FROM message")
            it.execSQL("DROP TABLE message")
            it.execSQL(
                "CREATE TABLE message(id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id INTEGER NOT NULL REFERENCES conversation(id) ON DELETE CASCADE, " +
                    "role TEXT NOT NULL, content TEXT NOT NULL, created_at INTEGER NOT NULL, media_jobs TEXT NOT NULL DEFAULT '', client_id TEXT, " +
                    "provisional INTEGER NOT NULL DEFAULT 0, repeatable INTEGER NOT NULL DEFAULT 0)",
            )
            it.execSQL("INSERT INTO message SELECT * FROM m2")
            it.execSQL("DROP TABLE m2")
        }
        db = ChatDb(context)
        assertEquals(listOf(null), marks(id))
        save(id, "Nyt svar", chosen)
        assertEquals(listOf(null, chosen), marks(id))
    }

    @Test
    fun anUnknownStoredValueIsNoMark() {
        for (raw in listOf(null, "", "c:", "x:m", "m")) assertNull(raw, CloudAnswer.fromStored(raw))
        for (by in listOf(chosen, fellBack)) assertEquals(by, CloudAnswer.fromStored(by.stored))
    }
}
