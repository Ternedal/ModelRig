package dk.ternedal.modelrig.data

import android.content.Context
import dk.ternedal.modelrig.logic.RecordedToolSave
import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import dk.ternedal.modelrig.net.MediaJobRef
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * U1-S3f rev. 1 (ChatGPT review 6429113092 on #2649), on the real ChatDb: what a recorded tool
 * turn saves, in both orders against the sync, and after the sync again.
 * P2.1: media queued before a card never take the reply id, so the final answer keeps its words.
 * P2.2: this device's line for a refused later model call is a note of its own, so the rig's
 * copy of the answer (which never holds it) cannot remove it.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class RecordedToolSavePersistenceTest {
    private lateinit var context: Context
    private lateinit var chatDb: ChatDb
    private val ref = "bbbbbbbb-0000-4000-8000-000000000001"
    private val rigA = "rig-a"
    private val conv = RemoteConversation(ref, "Tools", "tools", "qwen", 0)
    private val u = "dddddddd-0000-4000-8000-000000000001"
    private val reply = ConversationClient.replyMessageId(u)
    private val image = MediaJobRef("0123456789abcdef0123456789abcdef", MediaJobRef.Kind.IMAGE)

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

    private fun fresh() {
        chatDb.close()
        context.deleteDatabase("modelrig.db")
        chatDb = ChatDb(context)
    }

    private fun idOf(r: String): Long = chatDb.readableDatabase
        .rawQuery("SELECT id FROM conversation WHERE ref=?", arrayOf(r)).use { it.moveToFirst(); it.getLong(0) }

    /** The conversation as the phone has it before the turn: bound, the user message sent. */
    private fun bound(): Long {
        chatDb.syncLocal().applyFromRig(conv, rigA, listOf(RemoteMessage(1, "user", "Slet model x", "phone", u)), 1)
        return idOf(ref)
    }

    private fun sync(vararg ms: RemoteMessage) = chatDb.syncLocal().applyFromRig(conv, rigA, ms.toList(), ms.maxOf { it.seq })

    /** The assistant rows: (client id or "", words, media count). */
    private fun assistant(id: Long): List<Triple<String, String, Int>> {
        val ids = chatDb.readableDatabase.rawQuery(
            "SELECT client_id FROM message WHERE conv_id=? ORDER BY id", arrayOf(id.toString()),
        ).use { c -> buildList { while (c.moveToNext()) add(if (c.isNull(0)) "" else c.getString(0)) } }
        return chatDb.loadMessagesWithMedia(id).zip(ids).filter { it.first.role == "assistant" }
            .map { (m, cid) -> Triple(cid, m.content, m.mediaJobs.size) }
    }

    private fun plan(shown: String, parked: Boolean, answer: String?, followUp: String?) = RecordedToolSave.plan(
        shown, parked = parked, recorded = true, complete = true, answer = answer, followUp = followUp,
        replyId = reply, clean = { it },
    )

    /** What the screen saves for a finished turn (the send path's block). */
    private fun saveTurn(id: Long, p: RecordedToolSave.Plan, jobs: List<MediaJobRef>) {
        val reply = if (p.replyText.isNotBlank() || jobs.isNotEmpty()) p.replyText else null
        chatDb.addReplyAndNote(id, reply, jobs, p.replyId, false, p.note)
    }

    /** Rev. 2 (P2.2a): the reply and its note are written together or not at all. */
    @Test
    fun theReplyAndItsNoteAreOneWrite() {
        val id = bound()
        // A note whose write fails (an SQLite trigger) takes the reply with it.
        chatDb.writableDatabase.execSQL(
            "CREATE TEMP TRIGGER refuse_note BEFORE INSERT ON message WHEN NEW.content = 'Linje' " +
                "BEGIN SELECT RAISE(ABORT, 'no'); END",
        )
        runCatching { chatDb.addReplyAndNote(id, "Svar", emptyList(), reply, false, "Linje") }
        assertEquals("neither row", emptyList<Triple<String, String, Int>>(), assistant(id))
        chatDb.writableDatabase.execSQL("DROP TRIGGER refuse_note")
        assertEquals(dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED, chatDb.addReplyAndNote(id, "Svar", emptyList(), reply, false, "Linje"))
        assertEquals(listOf(Triple(reply, "Svar", 0), Triple("", "Linje", 0)), assistant(id))
        // A conversation that is gone: nothing written, false.
        assertEquals(dk.ternedal.modelrig.logic.LocalSave.Outcome.READ_ONLY, chatDb.addReplyAndNote(987654L, "Svar", emptyList(), reply, false, "Linje"))
        // Only a note (no reply row): the note alone.
        val other = bound2()
        assertEquals(dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED, chatDb.addReplyAndNote(other, null, emptyList(), null, false, "Linje"))
        assertEquals(listOf(Triple("", "Linje", 0)), assistant(other))
    }

    private fun bound2(): Long = chatDb.newConversation("tools", "qwen", "t")

    /**
     * N6 (ChatGPT review 6429559827 on #2649): the rollback also with media, and with the rig's
     * copy already synced before the local save. N7: a refused write answers false, explicitly.
     */
    @Test
    fun aRefusedNoteRollsBackMediaToo() {
        for (syncFirst in listOf(false, true)) {
            fresh()
            val id = bound()
            val rigReply = RemoteMessage(2, "assistant", "Billedet er bestilt.", "phone", reply, listOf(image))
            if (syncFirst) sync(rigReply)
            val before = assistant(id)
            chatDb.writableDatabase.execSQL(
                "CREATE TEMP TRIGGER refuse_note BEFORE INSERT ON message WHEN NEW.content = 'Linje' " +
                    "BEGIN SELECT RAISE(ABORT, 'no'); END",
            )
            val r = runCatching { chatDb.addReplyAndNote(id, "Billedet er bestilt.", listOf(image), reply, false, "Linje") }
            // N7: the contract is an answer, not an exception (insert() reports a refused row as -1).
            assertEquals("sync first: $syncFirst", Result.success(dk.ternedal.modelrig.logic.LocalSave.Outcome.FAILED), r)
            assertEquals("unchanged, sync first: $syncFirst", before, assistant(id))
            chatDb.writableDatabase.execSQL("DROP TRIGGER refuse_note")
            assertEquals(dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED, chatDb.addReplyAndNote(id, "Billedet er bestilt.", listOf(image), reply, false, "Linje"))
            sync(rigReply)
            assertEquals(
                "sync first: $syncFirst",
                listOf(Triple(reply, "Billedet er bestilt.", 1), Triple("", "Linje", 0)),
                assistant(id),
            )
        }
        // N7: a gone conversation answers READ_ONLY and writes nothing.
        assertEquals(dk.ternedal.modelrig.logic.LocalSave.Outcome.READ_ONLY, chatDb.addReplyAndNote(424242L, "x", listOf(image), reply, false, "y"))
    }

    @Test
    fun mediaBeforeACardNeverTakeTheFinalAnswersId() {
        for (syncFirst in listOf(false, true)) {
            fresh()
            val id = bound()
            // The turn parks a card with a picture already queued: saved as a local note.
            saveTurn(id, plan("", parked = true, answer = null, followUp = null), listOf(image))
            // The rig records the confirmation's final answer under the reply id.
            val rigReply = RemoteMessage(2, "assistant", "Model x er slettet.", "phone", reply)
            if (syncFirst) sync(rigReply)
            // The card is approved: the answer under the reply id (ToolConfirmationPolicy.Line).
            chatDb.addMessage(id, "assistant", "Model x er slettet.", emptyList(), clientId = reply)
            if (!syncFirst) sync(rigReply)
            sync(rigReply) // again: nothing changes
            assertEquals(
                "sync first: $syncFirst",
                listOf(Triple("", "", 1), Triple(reply, "Model x er slettet.", 0)),
                assistant(id),
            )
        }
    }

    @Test
    fun aDeniedCardsMediaStayAndTheAnswerKeepsItsWords() {
        val id = bound()
        saveTurn(id, plan("", parked = true, answer = null, followUp = null), listOf(image))
        chatDb.addMessage(id, "assistant", "Afvist. Intet blev ændret.", emptyList(), clientId = reply)
        sync(RemoteMessage(2, "assistant", "Afvist. Intet blev ændret.", "phone", reply))
        assertEquals(listOf(Triple("", "", 1), Triple(reply, "Afvist. Intet blev ændret.", 0)), assistant(id))
    }

    @Test
    fun aRefusedLaterModelCallOutlivesTheSync() {
        val line = "Rig'en afviste et senere modelkald i turen."
        for (syncFirst in listOf(false, true)) {
            fresh()
            val id = bound()
            val shown = "Billedet er bestilt.\n\n$line"
            val rigReply = RemoteMessage(2, "assistant", "Billedet er bestilt.", "phone", reply, listOf(image))
            if (syncFirst) sync(rigReply)
            saveTurn(id, plan(shown, parked = false, answer = "Billedet er bestilt.", followUp = line), listOf(image))
            if (!syncFirst) sync(rigReply)
            sync(rigReply)
            assertEquals(
                "sync first: $syncFirst",
                listOf(Triple(reply, "Billedet er bestilt.", 1), Triple("", line, 0)),
                assistant(id),
            )
        }
    }

    @Test
    fun thePlan() {
        // Parked: the shown text, no id. Recorded and answered with a line: the answer under
        // the id and the line as a note. Otherwise (no line, unrecorded, stopped): as before.
        assertEquals(RecordedToolSave.Plan("", null, null), plan("", parked = true, answer = null, followUp = null))
        assertEquals(RecordedToolSave.Plan("Svar", reply, "Linje"), plan("Svar\n\nLinje", parked = false, answer = "Svar", followUp = "Linje"))
        assertEquals(RecordedToolSave.Plan("Svar", reply, null), plan("Svar", parked = false, answer = "Svar", followUp = null))
        assertEquals(
            RecordedToolSave.Plan("Svar\n\nLinje", reply, null),
            RecordedToolSave.plan("Svar\n\nLinje", false, recorded = false, complete = true, answer = "Svar", followUp = "Linje", replyId = reply, clean = { it }),
        )
        assertEquals(
            RecordedToolSave.Plan("Sv", reply, null),
            RecordedToolSave.plan("Sv", false, recorded = true, complete = false, answer = null, followUp = null, replyId = reply, clean = { it }),
        )
        // The answer is cleaned as the screen cleans it.
        assertEquals("SVAR", RecordedToolSave.plan("x", false, true, true, "svar", "l", reply) { it.uppercase() }.replyText)
    }

    private fun offered(id: Long) = dk.ternedal.modelrig.logic.ReopenRetry
        .restore(chatDb.loadMessagesWithMedia(id), busy = false, rigDeleted = false) { it }.last().error

    /** P2.1 on #2668: only the named message in the named conversation, and nothing in a read-only one. */
    @Test
    fun aMessageMarkedNotRepeatableIsNeverOffered() {
        val id = chatDb.newConversation("tools", "qwen", "t")
        val other = chatDb.newConversation("tools", "qwen", "t2")
        chatDb.addMessage(id, "user", "Slet model x", clientId = u)
        chatDb.addMessage(other, "user", "Slet model x", clientId = u)
        assertEquals(true, offered(id) && offered(other))
        assertEquals(true, chatDb.markNotRepeatable(id, u))
        assertEquals(false, offered(id))
        assertEquals("the same id in another conversation", true, offered(other))
        assertEquals("the id stays for the sync", listOf(u), chatDb.loadMessagesWithMedia(id).map { it.clientId })
        // Storing it again does not make it repeatable.
        assertEquals(true, chatDb.addMessage(id, "user", "Slet model x", clientId = u))
        assertEquals(false, offered(id))
        assertEquals(false, chatDb.markNotRepeatable(id, "dddddddd-0000-4000-8000-000000000009"))
        assertEquals(true, chatDb.bindRig(other, rigA) && chatDb.markRigDeleted(other, rigA))
        assertEquals("read-only", false, chatDb.markNotRepeatable(other, u))
        assertEquals(listOf(true), chatDb.loadMessagesWithMedia(other).map { it.repeatable })
    }

    /** P2.1a on #2668: a message saved before the mark existed is kept and shown, never offered. */
    @Test
    fun aMessageFromBeforeTheMarkIsNeverOffered() {
        val id = chatDb.newConversation("tools", "qwen", "t")
        chatDb.addMessage(id, "user", "Slet model x", clientId = u)
        // The file as an earlier version left it: no such column.
        chatDb.writableDatabase.execSQL("ALTER TABLE message RENAME COLUMN repeatable TO before_the_mark")
        chatDb.close()
        chatDb = ChatDb(context)
        assertEquals(listOf("Slet model x"), chatDb.loadMessagesWithMedia(id).map { it.content })
        assertEquals(false, offered(id))
        chatDb.addMessage(id, "user", "Ny", clientId = "dddddddd-0000-4000-8000-000000000003")
        assertEquals(true, offered(id))
    }

    /**
     * P2.1 on #2671, on the real database and the wire: the message is marked, the screen still
     * holds its id, and the rig records again. The retry is refused by the saved mark, and
     * nothing at all reaches the rig. A missing row is refused too; an unmarked one is sent.
     */
    @Test
    fun aMarkedMessageIsRefusedWhateverTheScreenHolds() {
        val seen = java.util.Collections.synchronizedList(mutableListOf<String>())
        val rig = okhttp3.mockwebserver.MockWebServer()
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest): okhttp3.mockwebserver.MockResponse {
                seen += "${request.method} ${request.path.orEmpty().substringBefore('?')}"
                return okhttp3.mockwebserver.MockResponse().setBody("""{"conversations":[],"has_more":false,"next_cursor":""}""")
            }
        }
        rig.start()
        try {
            val id = chatDb.newConversation("tools", "qwen", "t")
            chatDb.addMessage(id, "user", "Slet model x", clientId = u)
            val onScreen = u // never cleared
            fun retry(conv: Long?, message: String): Result<String> = runCatching {
                dk.ternedal.modelrig.logic.RecordedRigTurn.tools(
                    dk.ternedal.modelrig.logic.RecordedRigTurn.Target(rig.url("/").toString(), "t"),
                    conversationRef = ref, userMessageId = message, userText = "Slet model x", model = "qwen",
                    binding = { chatDb.bindingOf(id) }, bind = { true }, stop = dk.ternedal.modelrig.logic.RecordedRigTurn.Stop(),
                    viaCloud = false, unreachable = { IllegalStateException("unreachable") },
                    retry = true, mayRepeat = { chatDb.mayRepeat(conv, message) },
                ) { _, recorded -> "sent ${recorded?.clientMessageId}" }
            }
            assertEquals("sent $u", retry(id, onScreen).getOrThrow())
            seen.clear()
            assertEquals(true, chatDb.markNotRepeatable(id, u))
            assertEquals("Beskeden kan ikke sendes igen, fordi handlingen måske allerede er udført. Skriv den igen, hvis den skal køres.",
                retry(id, onScreen).exceptionOrNull()?.message)
            assertEquals(true, retry(id, "dddddddd-0000-4000-8000-000000000009").isFailure)
            assertEquals(true, retry(null, u).isFailure)
            assertEquals("nothing reached the rig", emptyList<String>(), seen)
        } finally {
            rig.shutdown()
        }
    }
}
