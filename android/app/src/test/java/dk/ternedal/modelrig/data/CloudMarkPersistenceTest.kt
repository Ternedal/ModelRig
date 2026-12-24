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
    private val onRig = CloudAnswer("gpt-oss:120b-cloud", fallback = false, onRig = true)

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

    private val sync get() = db.syncLocal()
    private val conv = RemoteConversation(ref, "t", "rig", "qwen", 0)
    private fun fromRig(seq: Long, text: String) = sync.applyFromRig(conv, "rig-a", listOf(RemoteMessage(seq, "assistant", text, "windows", reply)), seq)
    private fun synced(): Long =
        db.readableDatabase.rawQuery("SELECT id FROM conversation WHERE ref=?", arrayOf(ref)).use { it.moveToFirst(); it.getLong(0) }
    /** A conversation the phone began, with [ref], before the rig has any of it. */
    private fun begun(): Long = db.newConversation("rig", "m", "t").also {
        db.writableDatabase.execSQL("UPDATE conversation SET ref=? WHERE id=?", arrayOf<Any>(ref, it))
    }

    /** Equal words are no proof: the rig's own answer is never marked by a cloud answer asked for elsewhere. */
    @Test
    fun theRigsOwnAnswerIsNotMarkedByEqualWordsInEitherOrder() {
        for (by in listOf(fellBack, chosen)) {
            close(); open()
            fromRig(1, "Ja.")
            save(synced(), "Ja.", by, clientId = reply)
            assertEquals("rig first", listOf(null), marks(synced()))
            close(); open()
            val id = begun()
            save(id, "Ja.", by, clientId = reply)
            assertEquals(listOf(by), marks(id))
            fromRig(1, "Ja.")
            assertEquals("cloud first", id to listOf(null), synced() to marks(id))
            assertEquals(false, db.conversationMeta(id)!!.cloudAnswered)
        }
    }

    /** The rig said that the cloud wrote this turn's answer: its own copy of those words is marked, in either order. */
    @Test
    fun anAnswerTheRigCallsTheCloudsIsMarkedInEitherOrder() {
        fromRig(1, "Slået op.")
        save(synced(), "Andre ord", onRig, clientId = reply)
        assertEquals("only the same words", listOf(null), marks(synced()))
        save(synced(), "Slået op.", onRig, clientId = reply)
        assertEquals(listOf(onRig), marks(synced()))
        close(); open()
        val id = begun()
        save(id, "Slået op.", onRig, clientId = reply)
        fromRig(1, "Slået op.")
        assertEquals(listOf(onRig), marks(id))
        fromRig(2, "Riggens nye svar")
        assertEquals(listOf(null), marks(id))
    }

    /** An ordinary cloud answer is written back to the rig: stored there as new, its mark survives the sync, whichever came first. */
    @Test
    fun aWrittenBackAnswerKeepsItsMark() {
        for (by in listOf(chosen, fellBack)) for (syncFirst in listOf(false, true)) {
            close(); open()
            val id = begun()
            save(id, "Fra cloud", by, clientId = reply)
            if (syncFirst) {
                fromRig(1, "Fra cloud")
                assertEquals("not known yet", listOf(null), marks(id))
            }
            db.cloudReplyIsOnRig(id, reply, "Fra cloud", by)
            if (!syncFirst) fromRig(1, "Fra cloud")
            assertEquals("$by, sync first: $syncFirst", listOf(by.copy(onRig = true)), marks(id))
            assertEquals(by.label, marks(id).single()!!.label)
            fromRig(2, "Riggens nye svar")
            assertEquals(listOf(null), marks(id))
            db.cloudReplyIsOnRig(id, reply, "Fra cloud", by)
            assertEquals("too late: other words", listOf(null), marks(id))
        }
    }

    /** U5-V8a: a spoken answer from the cloud, recorded by the rig or not, is marked when it is opened again. */
    @Test
    fun aSpokenCloudAnswerIsMarked() {
        val by = CloudAnswer.ofVoice(viaCloud = true, model = "gpt-oss:120b-cloud", answer = "Klokken otte")!!
        // Not recorded by the rig: saved from the phone's stream, on the answer alone.
        val local = db.newConversation("rig", "m", "a")
        db.addCompletedVoiceTurn(local, "Hvornår?", "Klokken otte", cloud = by)
        db.addCompletedVoiceTurn(local, "Og på riggen?", "Klokken ni")
        assertEquals(listOf(null, by, null, null), marks(local))
        assertEquals(true, db.conversationMeta(local)!!.cloudAnswered)
        // Recorded: the row is the rig's own, taken in by the sync before the mark is set.
        fromRig(1, "Klokken otte")
        assertEquals(listOf(null), marks(synced()))
        db.cloudReplyIsOnRig(synced(), reply, "Klokken otte", by)
        assertEquals(listOf(by.copy(onRig = true)), marks(synced()))
        db.cloudReplyIsOnRig(local, reply, "Klokken ni", by)
        assertEquals("only this turn's own answer", listOf(null, by, null, null), marks(local))
    }

    /** New app, then the 2.0.23 app's sync (which does not know the column), then the new app again. */
    @Test
    fun anOlderAppsNewWordsDoNotInheritTheMark() {
        val id = begun()
        save(id, "Reservens svar", fellBack, clientId = reply)
        db.writableDatabase.execSQL("UPDATE message SET content=?, media_jobs=?, provisional=0 WHERE client_id=?", arrayOf<Any>("Riggens svar", "", reply))
        db.close(); db = ChatDb(context)
        assertEquals(listOf(null), marks(id))
        assertEquals(false, db.listConversations().single().cloudAnswered)
        assertEquals(false, db.conversationMeta(id)!!.cloudAnswered)
    }

    /** The list and the reopened message read a mark the same way. */
    @Test
    fun anInvalidMarkCountsNowhere() {
        val id = db.newConversation("rig", "m", "t")
        save(id, "Svar", chosen)
        val good = chosen.storedFor("Svar")
        for ((raw, valid) in listOf(good to true, "" to false, "x" to false, "c:m" to false, "x" + good.drop(1) to false, good.dropLast(chosen.model.length) to false)) {
            db.writableDatabase.execSQL("UPDATE message SET cloud=? WHERE conv_id=?", arrayOf<Any>(raw, id))
            assertEquals(raw, listOf(if (valid) chosen else null), marks(id))
            assertEquals(raw, valid, db.listConversations().single().cloudAnswered)
            assertEquals(raw, valid, db.conversationMeta(id)!!.cloudAnswered)
        }
        db.writableDatabase.execSQL("UPDATE message SET cloud=?, role='user' WHERE conv_id=?", arrayOf<Any>(good, id))
        assertEquals("not a user's line", listOf(null) to false, marks(id) to db.listConversations().single().cloudAnswered)
    }

    /**
     * The user chose the rig, the turn fell back, and the writeback was the first the rig heard of the
     * conversation: it is registered there as the cloud's. A phone that then syncs it has no mark,
     * and must claim neither a choice nor an answer.
     */
    @Test
    fun aFallbackRegisteredByTheWritebackIsNotCalledAChoiceElsewhere() {
        val written = RemoteConversation(ref, "t", "cloud", "gpt", 0)
        sync.applyFromRig(written, "rig-a", listOf(
            RemoteMessage(1, "user", "Hej", "phone", "cccccccc-0000-4000-8000-000000000001"),
            RemoteMessage(2, "assistant", "Fra reserven", "phone", reply),
        ), 2)
        val c = db.listConversations().single()
        assertEquals("cloud" to false, c.source to c.cloudAnswered)
        assertEquals(listOf(null, null), marks(c.id))
        val said = dk.ternedal.modelrig.ui.chat.ConvRowUi(c.id, c.title, "", "", c.source == "cloud", active = false, cloudAnswered = c.cloudAnswered).origin
        assertEquals("Registreret som cloud-samtale", said)
        for (claim in listOf("valgt", "startet", "svaret", "brugt")) assertEquals(claim, false, claim in said.lowercase())
    }

    /** A conversation begun with the cloud chosen, whose turn failed or was then answered by the rig. */
    @Test
    fun choosingTheCloudIsNotAnAnswerFromIt() {
        val id = db.newConversation("cloud", "m", "t")
        assertEquals(false, db.conversationMeta(id)!!.cloudAnswered)
        db.addMessage(id, "user", "Hej")
        save(id, "Fra riggen", null)
        assertEquals(false, db.conversationMeta(id)!!.cloudAnswered)
        fun row(cloud: Boolean, answered: Boolean) =
            dk.ternedal.modelrig.ui.chat.ConvRowUi(1, "t", "", "", cloud, active = false, cloudAnswered = answered).origin
        assertEquals("Registreret som rig-samtale", row(cloud = false, answered = false))
        assertEquals("Registreret som cloud-samtale", row(cloud = true, answered = false))
        assertEquals("Cloud har svaret i samtalen", row(cloud = true, answered = true))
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
    fun aStoredMarkIsReadOnlyWithItsOwnWords() {
        for (by in listOf(chosen, fellBack, onRig, fellBack.copy(onRig = true))) {
            val raw = by.storedFor("ord")
            assertEquals(by, CloudAnswer.fromStored(raw, "assistant", "ord"))
            assertNull(CloudAnswer.fromStored(raw, "assistant", "andre ord"))
            assertNull(CloudAnswer.fromStored(raw, "user", "ord"))
            assertNull(CloudAnswer.fromStored(by.storedFor(" "), "assistant", " "))
        }
        assertNull(CloudAnswer.fromStored(null, "assistant", "ord"))
    }
}
