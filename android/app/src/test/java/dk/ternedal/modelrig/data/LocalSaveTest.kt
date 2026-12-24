package dk.ternedal.modelrig.data

import android.content.Context
import dk.ternedal.modelrig.logic.ConversationOpen
import dk.ternedal.modelrig.logic.InterruptedReply
import dk.ternedal.modelrig.logic.LocalSave
import dk.ternedal.modelrig.logic.ReopenRetry
import dk.ternedal.modelrig.logic.ToolConfirmationPolicy
import dk.ternedal.modelrig.logic.TurnAdmission
import kotlinx.coroutines.CompletableDeferred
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
            fun mayStart() = TurnAdmission.mayStart(busy = false, cardOpen = false, readOnlyOnScreen = false, loading = opening.closed)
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

    /** P2.3a on #2689: the database cannot be read. The chat stays closed until a new attempt has read it. */
    @Test
    fun aConversationThatCouldNotBeReadIsNotAnEmptyOne() = runBlocking {
        val a = db.newConversation("rig", "m", "A").also { db.addMessage(it, "user", "Fra A") }
        val opening = ConversationOpen()
        val screen = mutableListOf<String>()
        fun mayStart() = TurnAdmission.mayStart(busy = false, cardOpen = false, readOnlyOnScreen = false, loading = opening.closed)
        suspend fun open() = opening.load(opening.begin(), {}, { texts(a) }) { screen += it }
        db.writableDatabase.execSQL("ALTER TABLE message RENAME TO away")
        assertFalse("a failure is not thrown into the screen", open())
        assertEquals(ConversationOpen.State.FAILED, opening.state)
        assertFalse("no turn from a conversation that is not on screen", mayStart())
        assertFalse("a second attempt that fails keeps it closed", open())
        assertFalse(mayStart())
        db.writableDatabase.execSQL("ALTER TABLE away RENAME TO message")
        assertTrue(open())
        assertEquals(listOf("Fra A"), screen)
        assertTrue(mayStart())
        opening.load(opening.begin(), { error("queue") }, { 1 }) {}
        opening.none()
        assertTrue("a new conversation is not held by a failed one", mayStart())
    }

    /** The chat screen's effect on [opening], with the real reads: each [run] cancels the one before, as Compose does. */
    private inner class Screen(private val scope: CoroutineScope, val opening: ConversationOpen = ConversationOpen()) {
        var shown: Long? = null
        val list = mutableListOf<String>()
        var reads = 0
        private var effect: Job? = null
        fun run(requested: Long?, ready: suspend () -> Unit = {}): Job {
            effect?.cancel()
            return scope.launch {
                opening.open(requested, shown, clear = { list.clear(); shown = requested }, ready = ready, read = { id ->
                    reads++
                    db.conversationMeta(id)?.let { texts(id) }
                }) { list += it }
            }.also { effect = it }
        }
        fun mayStart() = TurnAdmission.mayStart(busy = false, cardOpen = false, readOnlyOnScreen = false, loading = opening.closed)
    }

    /** P2.3a, second part: a conversation that is not here is not the same as one without messages. */
    @Test
    fun aMissingConversationIsNotAnEmptyOne() = runBlocking {
        val screen = Screen(this)
        val empty = db.newConversation("rig", "m", "Tom")
        screen.run(empty).join()
        assertEquals(ConversationOpen.State.READY, screen.opening.state)
        assertTrue(screen.mayStart())
        screen.run(987654L).join()
        assertEquals(ConversationOpen.State.FAILED, screen.opening.state)
        assertFalse(screen.mayStart())
        screen.run(null).join()
        assertTrue("a new conversation can be started from there", screen.mayStart())
    }

    /** P2.3b: "Prøv igen" twice. The second cancels the first while the same conversation is loading. */
    @Test
    fun aSecondAttemptOnTheSameConversationReadsItAgain() = runBlocking {
        val a = db.newConversation("rig", "m", "A").also { db.addMessage(it, "user", "Fra A") }
        val screen = Screen(this)
        val never = CompletableDeferred<Unit>()
        val first = screen.run(a, ready = { never.await() })
        yield()
        assertEquals(ConversationOpen.State.LOADING, screen.opening.state)
        val second = screen.run(a)
        withTimeout(5_000) { joinAll(first, second) }
        assertEquals(ConversationOpen.State.READY, screen.opening.state)
        assertEquals(listOf("Fra A"), screen.list)
        assertTrue(screen.mayStart())
        // On screen and ready: the same id again leaves the list alone (#789).
        screen.list += "et svar undervejs"
        val reads = screen.reads
        screen.run(a).join()
        assertEquals(reads, screen.reads)
        assertEquals(listOf("Fra A", "et svar undervejs"), screen.list)
    }

    /** The effect is cancelled before the next opening has begun: that is no failure, and it is passed on. */
    @Test
    fun aCancelledOpeningIsNotAFailedOne() = runBlocking {
        val opening = ConversationOpen()
        val mine = opening.begin()
        var passedOn = false
        val job = launch {
            try { opening.load(mine, {}, { CompletableDeferred<Int>().await() }) {} } catch (e: kotlinx.coroutines.CancellationException) { passedOn = true; throw e }
        }
        yield()
        job.cancel(); job.join()
        assertEquals(ConversationOpen.State.LOADING, opening.state)
        assertTrue(passedOn)
    }

    /** A -> B -> A, each read held back: only the last opening decides, whatever the others end as. */
    @Test
    fun onlyTheLastOpeningDecides() = runBlocking {
        for (endings in listOf(listOf("rows", "fails"), listOf("fails", "cancelled"), listOf("cancelled", "rows"))) {
            val opening = ConversationOpen()
            val screen = mutableListOf<String>()
            fun start(name: String, gate: CompletableDeferred<String>): Job {
                val mine = opening.begin()
                return launch { opening.load(mine, {}, { gate.await() }) { screen += "$name:$it" } }
            }
            val gates = List(3) { CompletableDeferred<String>() }
            val a1 = start("A1", gates[0]); val b = start("B", gates[1]); val a2 = start("A2", gates[2])
            yield()
            for ((n, job) in listOf(a1, b).withIndex()) {
                when (endings[n]) {
                    "rows" -> gates[n].complete("x")
                    "fails" -> gates[n].completeExceptionally(IllegalStateException("disk"))
                    else -> job.cancel()
                }
                job.join()
                assertEquals("$endings: still loading A", ConversationOpen.State.LOADING, opening.state)
            }
            gates[2].complete("y"); a2.join()
            assertEquals(listOf("A2:y"), screen)
            assertEquals(ConversationOpen.State.READY, opening.state)
        }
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
        val open = lines.indexOf("LaunchedEffect(openConvId, openAttempt) {")
        assertEquals("the effect decides nothing itself", "val published = opening.open(openConvId, shown = convId, clear = {", lines[open + 1])
        val load = lines.indexOf("}, ready = { $L.cards.settled() }, read = { id -> withContext(Dispatchers.IO) {")
        assertTrue(load > open)
        assertTrue("convId = openConvId" in lines.subList(open, load))
        // Everything that starts a turn asks the gate.
        for (guard in listOf(
            "if (rigDeleted || opening.closed) return@onSend",
            "if (busy || rigDeleted || opening.closed) return@retry",
            "if (opening.closed) { voiceError = opening.closedText; return }",
            "sendEnabled = canSendNow && !busy && !opening.closed &&",
        )) assertEquals(guard, 1, lines.count { it == guard })
        // A failed read: its own screen with a new attempt, which the effect takes up.
        val failed = lines.indexOf("if (opening.failed) {")
        assertEquals("} else if (messages.isEmpty()) {", lines.drop(failed).first { it.startsWith("} else if") })
        assertTrue(lines.drop(failed).take(10).any { it.startsWith("TextButton(onClick = { openAttempt++ })") })
        // N5: read-only is published with the messages, and a mark that landed meanwhile is kept.
        assertEquals("if (deletedOnRig) rigDeleted = true", lines[lines.indexOf("} }) { (meta, msgs, deletedOnRig) ->") + 1])
        assertEquals("if (opening.closed) {", lines[lines.indexOf("fun startVoiceCaptureGuarded(): Boolean {") + 1])
    }
}
