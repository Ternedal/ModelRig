package dk.ternedal.modelrig.data

import android.content.Context
import dk.ternedal.modelrig.logic.ConversationOpen
import dk.ternedal.modelrig.logic.InterruptedReply
import dk.ternedal.modelrig.logic.LocalSave
import dk.ternedal.modelrig.logic.ReopenRetry
import dk.ternedal.modelrig.logic.ToolConfirmationPolicy
import dk.ternedal.modelrig.logic.TurnAdmission
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.yield
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/** A reply the phone could not store says so and never ends the turn (parity with #2663 P2.2 and #2679). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class LocalSaveTest {
    private lateinit var context: Context
    private lateinit var db: ChatDb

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

    private fun save(id: Long) = LocalSave.attempt { db.addReplyAndNote(id, "Svar", emptyList(), null, false, null) }

    @Test
    fun aStoredReplyHasNoLineAndARefusedOneSaysWhy() {
        val open = db.newConversation("rig", "m", "Åben")
        assertNull(save(open))
        assertEquals(listOf("Svar"), db.loadMessagesWithMedia(open).map { it.content })

        val deleted = db.newConversation("rig", "m", "Slettet på riggen")
        assertTrue(db.bindRig(deleted, "rig-a"))
        assertTrue(db.markRigDeleted(deleted, "rig-a"))
        assertEquals(LocalSave.READ_ONLY, save(deleted))
        assertEquals("gone here", LocalSave.READ_ONLY, save(987654L))
    }

    private fun refuseRows() =
        db.writableDatabase.execSQL("CREATE TRIGGER full BEFORE INSERT ON message BEGIN SELECT RAISE(ABORT, 'full'); END")

    /** The database refuses the row (insert answers -1), or throws: the write failed, not the conversation. */
    @Test
    fun aFailedWriteIsNotCalledADeletedConversation() {
        val open = db.newConversation("rig", "m", "Åben")
        refuseRows()
        assertEquals(LocalSave.NOT_WRITTEN, save(open))
        assertEquals(LocalSave.NOT_WRITTEN, LocalSave.attempt { db.saveLine(open, "Linje", emptyList()) })
        db.writableDatabase.execSQL("DROP TABLE message")
        assertEquals(LocalSave.NOT_WRITTEN, save(open))
        assertEquals(LocalSave.NOT_WRITTEN, LocalSave.attempt { throw android.database.sqlite.SQLiteFullException() })
    }

    /** P2.1 on #2689: the reason is the write's own; a deletion that lands right after changes nothing. */
    @Test
    fun aDeletionAfterAFailedWriteDoesNotChangeTheReason() {
        val open = db.newConversation("rig", "m", "Åben")
        assertTrue(db.bindRig(open, "rig-a"))
        refuseRows()
        val why = LocalSave.attempt {
            db.addReplyAndNote(open, "Svar", emptyList(), null, false, null).also { assertTrue(db.markRigDeleted(open, "rig-a")) }
        }
        assertEquals(LocalSave.NOT_WRITTEN, why)
        assertEquals("the next one is read-only", LocalSave.READ_ONLY, save(open))
    }

    /** N1 on #2689: whatever the save does, the line is shown, O5 runs and the chat is free. */
    @Test
    fun aTurnEndsWhateverTheSaveDid() = runBlocking {
        suspend fun end(save: (() -> LocalSave.Outcome)?): List<String> {
            val seen = mutableListOf<String>()
            LocalSave.finishTurn(save, { seen += "line=$it" }, { seen += "o5" }, { seen += "free" })
            return seen
        }
        assertEquals(listOf("line=null", "o5", "free"), end(null))
        val open = db.newConversation("rig", "m", "Åben")
        val write = { db.addReplyAndNote(open, "Svar", emptyList(), null, false, null) }
        assertEquals(listOf("line=null", "o5", "free"), end(write))
        refuseRows()
        assertEquals(listOf("line=${LocalSave.NOT_WRITTEN}", "o5", "free"), end(write))
        assertEquals(listOf("line=${LocalSave.NOT_WRITTEN}", "o5", "free"), end { throw android.database.sqlite.SQLiteFullException() })
        val seen = mutableListOf<String>()
        runCatching { LocalSave.finishTurn(null, { error("screen") }, { seen += "o5" }, { seen += "free" }) }
        assertEquals(listOf("free"), seen)
    }

    /** One slow storage thread that stands still until [open]. */
    private class Slow {
        val gate = java.util.concurrent.CountDownLatch(1)
        private val pool = java.util.concurrent.Executors.newSingleThreadExecutor()
        val queue = LocalSave.Queue(CoroutineScope(SupervisorJob() + pool.asCoroutineDispatcher()))
        fun hold() = pool.execute { gate.await() }
        fun open() = gate.countDown()
        fun close() { open(); pool.shutdown() }
    }

    private fun texts(id: Long) = db.loadMessagesWithMedia(id).map { it.content }

    /** P2.2 on #2689: the screen is left before the save has begun; the line is stored all the same. */
    @Test
    fun leavingTheScreenDoesNotLoseACardsLine() = runBlocking {
        val id = db.newConversation("rig", "m", "Kort")
        val slow = Slow()
        try {
            slow.hold()
            val screen = CoroutineScope(coroutineContext + Job())
            val stored = slow.queue.add { db.saveLine(id, "Udløbet", emptyList()) }
            screen.launch { stored.await() }
            screen.cancel()
            assertEquals(emptyList<String>(), texts(id))
            slow.open()
            // Nobody asks for it any more; only the database is looked at.
            withTimeout(5_000) { while (texts(id).isEmpty()) delay(10) }
            assertEquals(listOf("Udløbet"), texts(id))
        } finally { slow.close() }
    }

    /** P2.2 on #2689: the next question waits for a slow line, so a reopen still offers "Prøv igen" for it. */
    @Test
    fun theNextTurnIsAdmittedAfterACardsLine() = runBlocking {
        val id = db.newConversation("rig", "m", "Kort")
        val u = ChatDb.newConversationRef()
        val slow = Slow()
        try {
            slow.hold()
            slow.queue.add { db.saveLine(id, "Udløbet", emptyList()) }
            val send = launch {
                slow.queue.settled()
                TurnAdmission.admit(id, { db.isRigDeleted(it) }, { error("exists") }) { db.addMessage(it, "user", "Næste", clientId = u) }
            }
            repeat(20) { yield() }
            assertEquals("nothing is admitted while the line waits", emptyList<String>(), texts(id))
            slow.open()
            withTimeout(5_000) { send.join() }
            assertEquals(listOf("Udløbet", "Næste"), texts(id))
            val shown = ReopenRetry.restore(db.loadMessagesWithMedia(id), busy = false, rigDeleted = false) { it }
            assertTrue("the unanswered question offers a retry", shown.last().error)
        } finally { slow.close() }
    }

    /** A UI thread that runs a step only when told to. */
    private class Steps : kotlinx.coroutines.CoroutineDispatcher() {
        private val tasks = java.util.concurrent.LinkedBlockingQueue<Runnable>()
        override fun dispatch(context: kotlin.coroutines.CoroutineContext, block: Runnable) { tasks.add(block) }
        fun runAll() { while (true) (tasks.poll() ?: return).run() }
    }

    /**
     * P2.2a on #2689: the card's step runs once, and then its coroutine never gets another turn.
     * Whoever waits for the queue still sees both the answer and the note.
     */
    @Test
    fun aCardsAnswerAndNoteAreOneStepInTheQueue() = runBlocking {
        val id = db.newConversation("rig", "m", "Kort")
        val slow = Slow()
        val ui = Steps()
        try {
            slow.hold()
            var card: String? = "c1"
            val apply = CoroutineScope(ui).launch {
                ToolConfirmationPolicy.apply(
                    cid = "c1", ownerConv = id, next = null, error = dk.ternedal.modelrig.net.ModelRigClientException("expired", 410),
                    carried = emptyList(), notices = listOf("Note"),
                    host = object : ToolConfirmationPolicy.Host {
                        override fun currentConv(): Long? = id
                        override fun currentCardId() = card
                        override fun show(text: String, media: List<dk.ternedal.modelrig.net.MediaJobRef>) = Unit
                        override fun setCard(card0: dk.ternedal.modelrig.net.ToolTurn?) { card = null }
                        override fun setCardError(text: String) = Unit
                        override suspend fun persist(conv: Long, lines: List<ToolConfirmationPolicy.Line>) {
                            slow.queue.addAll(lines.map { l -> { db.saveLine(conv, l.text, l.media, l.replyId) } }).forEach { it.await() }
                        }
                    },
                )
            }
            ui.runAll()
            assertNull("the card is gone: a new turn may start", card)
            slow.open()
            withTimeout(5_000) { slow.queue.settled() }
            assertTrue("the card's coroutine has not come back", apply.isActive)
            assertEquals("a reopen reads both", listOf(ToolConfirmationPolicy.EXPIRED_TEXT, "Note"), texts(id))
            db.addMessage(id, "user", "Næste", clientId = ChatDb.newConversationRef())
            assertTrue(ReopenRetry.restore(db.loadMessagesWithMedia(id), busy = false, rigDeleted = false) { it }.last().error)
            apply.cancel(); ui.runAll()
        } finally { slow.close() }
    }

    /** P2.3 on #2689: a slow card line, a reopen, an attempt to send, and on to another conversation. */
    @Test
    fun noTurnStartsBeforeTheConversationIsOnScreen() = runBlocking {
        val a = db.newConversation("rig", "m", "A").also { db.addMessage(it, "user", "Fra A") }
        val b = db.newConversation("rig", "m", "B").also { db.addMessage(it, "user", "Fra B") }
        val slow = Slow()
        try {
            slow.hold()
            slow.queue.add { db.saveLine(a, "Udløbet", emptyList()) }
            val opening = ConversationOpen()
            val screen = mutableListOf<String>()
            fun mayStart() = TurnAdmission.mayStart(busy = false, cardOpen = false, readOnlyOnScreen = false, loading = opening.loading)
            suspend fun open(id: Long, mine: Int) = opening.load(mine, { slow.queue.settled() }, { texts(id) }) { screen += it }
            assertTrue(mayStart())

            val first = opening.begin()
            var firstShown: Boolean? = null
            val loadA = launch { firstShown = open(a, first) }
            repeat(20) { yield() }
            assertFalse("A is not on screen yet", mayStart())

            // On to B; A's load is not cancelled here, the worst case.
            val second = opening.begin()
            var secondShown: Boolean? = null
            val loadB = launch { secondShown = open(b, second) }
            yield()
            slow.open()
            withTimeout(5_000) { joinAll(loadA, loadB) }
            assertEquals(false, firstShown)
            assertEquals(true, secondShown)
            assertEquals("only B's rows", listOf("Fra B"), screen)
            assertTrue(mayStart())
        } finally { slow.close() }
    }

    @Test
    fun aLeftOrFailedOpeningNeverClosesOrOpensForItsSuccessor() = runBlocking {
        val opening = ConversationOpen()
        val left = opening.begin()
        val next = opening.begin()
        assertFalse(opening.load(left, {}, { 1 }) { error("published") })
        assertTrue("the successor is still loading", opening.loading)
        runCatching { opening.load(left, {}, { error("disk") }) {} }
        assertTrue(opening.loading)
        runCatching { opening.load(next, { throw kotlinx.coroutines.CancellationException() }, { 1 }) {} }
        assertTrue("cancelled: whoever took over decides", opening.loading)
        assertTrue(runCatching { opening.load(next, {}, { error("disk") }) {} }.isFailure)
        assertFalse("a failed read does not close the chat for good", opening.loading)
        opening.begin(); opening.none()
        assertFalse("a new conversation has nothing to wait for", opening.loading)
    }

    @Test
    fun theLineFollowsTheInterruptedOne() {
        assertEquals("_[ikke gemt på telefonen: x]_", LocalSave.note(null, "x"))
        assertEquals("_[afbrudt]_\n\n_[ikke gemt på telefonen: x]_", LocalSave.note(InterruptedReply.NOTE, "x"))
    }

    /** Only the very message is marked: after a switch away and back, an equal row is another one. */
    @Test
    fun onlyTheMessageItselfIsMarked() {
        data class M(val text: String, val note: String? = null)
        val mine = M("Svar")
        val list = mutableListOf(M("Svar"), mine)
        LocalSave.mark(list, mine) { it.copy(note = "n") }
        assertEquals(listOf(M("Svar"), M("Svar", "n")), list)
        val reopened = mutableListOf(M("Svar"))
        LocalSave.mark(reopened, mine) { it.copy(note = "n") }
        LocalSave.mark(reopened, null) { it.copy(note = "n") }
        assertEquals(listOf(M("Svar")), reopened)
    }

    /** The screen's wiring: every save of an assistant line, and everything that waits for a card's. */
    @Test
    fun theChatScreenChecksEverySave() {
        val L = "dk.ternedal.modelrig.logic.LocalSave"
        val lines = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readLines().map { it.trim() }.filter { !it.startsWith("//") }
        assertTrue("no assistant line is saved unchecked", lines.none { Regex("""db\.addMessage\(\w+, "assistant"""").containsMatchIn(it) })
        val turns = lines.indices.filter { "db.addReplyAndNote(" in lines[it] }
        assertEquals(2, turns.size)
        for (at in turns) {
            assertEquals("$L.finishTurn(", lines[at - 2])
            assertTrue(lines[at - 1].startsWith("save = if ("))
            assertTrue("released", lines.drop(at).first { it.startsWith("release = ") } == "release = { busy = false },")
        }
        assertEquals(1, lines.count { it == "if (notSaved != null && shown()) messages.getOrNull(idx)?.let { messages[idx] = it.copy(note = $L.note(it.note, notSaved)) }" })
        assertEquals(1, lines.count { it == "if (notSaved != null && shown()) messages.getOrNull(i)?.let { messages[i] = it.copy(note = $L.note(it.note, notSaved)) }" })
        assertEquals(listOf(
            "val stored = $L.cards.add { db.saveLine(expiredConv, line.text, line.mediaJobs) }",
            "val stored = $L.cards.addAll(lines.map { l -> { db.saveLine(conv, l.text, l.media, l.replyId) } })",
        ), lines.filter { "db.saveLine(" in it })
        // The expiry belongs to the card's owner, read before the card goes.
        val owner = lines.indexOf("val expiredConv = pendingToolOwner?.conversation")
        assertEquals("pendingTool = null", lines[owner + 1])
        assertTrue(lines.any { it == "if (expiredConv == convId) messages.add(line)" })
        // Voice, send and retry wait for a card's line; so does a reopen, behind its gate.
        val waits = lines.indices.filter { lines[it].startsWith("$L.cards.settled()") }.map { lines[it + 1] to lines[it - 1] }
        assertEquals(3, waits.size)
        assertEquals("val receipt = withContext(Dispatchers.IO) {", waits[0].first)
        assertEquals("val admission = withContext(Dispatchers.IO) {", waits[1].first)
        assertEquals("scope.launch {", waits[2].second)
        val load = lines.indexOf("val published = opening.load(mine, ready = { $L.cards.settled() }, read = { withContext(Dispatchers.IO) {")
        assertTrue(load > lines.indexOf("val mine = opening.begin()") && lines.indexOf("val mine = opening.begin()") > 0)
        // Everything that starts a turn asks the gate.
        for (guard in listOf(
            "if (rigDeleted || opening.loading) return@onSend",
            "if (busy || rigDeleted || opening.loading) return@retry",
            "if (opening.loading) { voiceError = CONVERSATION_LOADING; return }",
            "sendEnabled = canSendNow && !busy && !opening.loading &&",
        )) assertEquals(guard, 1, lines.count { it == guard })
        assertEquals("if (opening.loading) {", lines[lines.indexOf("fun startVoiceCaptureGuarded(): Boolean {") + 1])
    }
}
