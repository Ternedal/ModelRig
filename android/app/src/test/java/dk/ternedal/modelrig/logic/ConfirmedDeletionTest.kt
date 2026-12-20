package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.launch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Codex review 6428979906 on #2643: a voice turn that learns of a deletion marks it, as text turns do. */
class ConfirmedDeletionTest {
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"

    @Test
    fun onlyTheRigsOwnConfirmedDeletionIsMarked() {
        val confirmed = mutableListOf<String>()
        val marked = mutableListOf<String>()
        fun run(err: Throwable?, ref: String? = this.ref, key: String? = "rig-a", confirm: Boolean = true) =
            ConfirmedDeletion.mark(err, ref, key, { confirmed += it; confirm }, { marked += it; true })
        assertTrue(run(ConversationGoneException(fromRig = true)))
        assertEquals(listOf(ref), confirmed)
        assertEquals(listOf("rig-a"), marked)
        // Not confirmed by the authority's own read: not marked.
        assertFalse(run(ConversationGoneException(fromRig = true), confirm = false))
        assertEquals(1, marked.size)
        // A local refusal, another error, no error, no reference or no rig key: nothing asked.
        val asked = confirmed.size
        assertFalse(run(ConversationGoneException(fromRig = false)))
        assertFalse(run(ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)))
        assertFalse(run(IllegalStateException("x")))
        assertFalse(run(null))
        assertFalse(run(ConversationGoneException(fromRig = true), ref = null))
        assertFalse(run(ConversationGoneException(fromRig = true), key = null))
        assertEquals("no confirmation asked", asked, confirmed.size)
    }

    private val gone = ConversationGoneException(fromRig = true)

    private class Calls {
        val marked = mutableListOf<Pair<Long, String>>()
        val shown = mutableListOf<Long>()
    }

    private fun after(
        calls: Calls, err: Throwable = gone, conv: Long? = 7L,
        ref: (Long) -> String? = { this.ref }, confirm: (String) -> Boolean = { true },
        markDb: (Long, String) -> Boolean = { _, _ -> true },
    ) = kotlinx.coroutines.runBlocking {
        ConfirmedDeletion.markAfterFailure(
            err, conv, "rig-a", ref, confirm,
            markDb = { c, k -> calls.marked += c to k; markDb(c, k) },
            onMarked = { calls.shown += it },
        )
    }

    /** Rev. 1: the turn's conversation and rig are marked, and the screen told, only on a confirmed mark. */
    @Test
    fun aConfirmedDeletionMarksTheTurnsConversationAndTellsTheScreen() {
        val ok = Calls()
        assertTrue(after(ok))
        assertEquals(listOf(7L to "rig-a"), ok.marked)
        assertEquals(listOf(7L), ok.shown)
        // N1: every failure on the way leaves it unmarked and the screen untold.
        val cases = listOf(
            "not the rig's" to Calls().also { assertFalse(after(it, err = ConversationGoneException(fromRig = false))) },
            "another error" to Calls().also { assertFalse(after(it, err = java.io.IOException("x"))) },
            "no conversation" to Calls().also { assertFalse(after(it, conv = null)) },
            "no rig key" to Calls().also { c -> assertFalse(kotlinx.coroutines.runBlocking { ConfirmedDeletion.markAfterFailure(gone, 7L, null, { ref }, { true }, { a, b -> c.marked += a to b; true }, { c.shown += it }) }) },
            "no reference" to Calls().also { assertFalse(after(it, ref = { null })) },
            "reference throws" to Calls().also { assertFalse(after(it, ref = { error("db") })) },
            "not confirmed" to Calls().also { assertFalse(after(it, confirm = { false })) },
            "read throws" to Calls().also { assertFalse(after(it, confirm = { throw java.io.IOException("net") })) },
            "mark refused" to Calls().also { assertFalse(after(it, markDb = { _, _ -> false })) },
            "mark throws" to Calls().also { assertFalse(after(it, markDb = { _, _ -> error("db") })) },
        )
        cases.forEach { (why, c) -> assertTrue(why, c.shown.isEmpty()) }
        assertTrue(cases.take(5).all { it.second.marked.isEmpty() })
    }

    /**
     * Rev. 1 (P2-CD1): a Stop while the deletion is confirmed cannot leave the database marked
     * and the screen writable. Deterministic: the read waits until the turn is cancelled.
     */
    @Test(timeout = 30_000)
    fun aStopDuringTheConfirmationStillTellsTheScreen() {
        var ioThread: Thread? = null
        var callerThread: Thread? = null
        val io = java.util.concurrent.Executors.newSingleThreadExecutor { r -> Thread(r, "io-test").also { ioThread = it } }
        val caller = java.util.concurrent.Executors.newSingleThreadExecutor { r -> Thread(r, "caller-test").also { callerThread = it } }
        try {
            val inRead = java.util.concurrent.CountDownLatch(1)
            val release = java.util.concurrent.CountDownLatch(1)
            val calls = Calls()
            // Rev. 3 (P2-CD2b): where each step ran. The reference, the read and the mark block
            // (database, network), so they run on IO; only the screen's update runs on the caller.
            val ranOn = java.util.concurrent.ConcurrentHashMap<String, Thread>()
            var shownOn: Thread? = null
            var result: Boolean? = null
            kotlinx.coroutines.runBlocking {
                val turn = launch(caller.asCoroutineDispatcher()) {
                    result = ConfirmedDeletion.markAfterFailure(
                        gone, 7L, "rig-a",
                        ref = { ranOn["ref"] = Thread.currentThread(); ref },
                        confirm = { ranOn["confirm"] = Thread.currentThread(); inRead.countDown(); release.await(); true },
                        markDb = { c, k -> ranOn["markDb"] = Thread.currentThread(); calls.marked += c to k; true },
                        onMarked = { calls.shown += it; shownOn = Thread.currentThread() },
                        io = io.asCoroutineDispatcher(),
                    )
                }
                kotlinx.coroutines.withContext(Dispatchers.IO) { assertTrue(inRead.await(5, java.util.concurrent.TimeUnit.SECONDS)) }
                turn.cancel()
                release.countDown()
                turn.join()
                assertTrue(turn.isCancelled)
            }
            assertEquals(listOf(7L to "rig-a"), calls.marked)
            assertEquals("the screen is told, too", listOf(7L), calls.shown)
            assertEquals(true, result)
            assertEquals(setOf("ref", "confirm", "markDb"), ranOn.keys)
            ranOn.forEach { (step, t) -> assertTrue("$step on the IO thread, not ${t.name}", ioThread != null && t === ioThread) }
            // Rev. 2 (N2): on the caller's own thread, not merely off the IO one.
            assertTrue("back on the caller's dispatcher", shownOn != null && shownOn === callerThread)
        } finally {
            // Rev. 3 (N4): both executors go, whatever failed above.
            caller.shutdownNow()
            io.shutdownNow()
        }
    }

    /**
     * The voice turn's catch, exactly (P2-CD2): the caught error, the turn's own conversation and
     * the rig the turn started on. Any change to an argument (the error as null, the screen's
     * current conversation, the rig chosen now) fails here.
     */
    @Test
    fun theVoiceTurnMarksAConfirmedDeletion() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val start = ui.indexOf("if (!playbackStop.get()) voiceError = safeErrorText(e, \"stemme-fejl\")")
        assertTrue(start > 0)
        assertTrue("in the turn's own catch", ui.lastIndexOf("} catch (e: Exception) {", start) > ui.lastIndexOf("} catch (e: CancellationException) {", start))
        val block = ui.substring(start, ui.indexOf("} finally {", start))
        val call = block.substring(block.indexOf("dk.ternedal.modelrig.logic.ConfirmedDeletion.markAfterFailure("))
        fun norm(t: String) = t.lines().map { it.trim() }.filter { it.isNotEmpty() }.joinToString("\n")
        fun code(t: String) = t.lines().map { it.trim() }.filter { it.isNotEmpty() && !it.startsWith("//") }.joinToString("\n")
        assertEquals(
            norm(
                """
                dk.ternedal.modelrig.logic.ConfirmedDeletion.markAfterFailure(
                err = e,
                conv = voiceConv,
                rigKey = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(voiceBaseAtStart, voiceTokenAtStart).key,
                ref = { c -> db.conversationRef(c) },
                confirm = { ref -> dk.ternedal.modelrig.net.ConversationClient(voiceBaseAtStart, voiceTokenAtStart).confirmGone(ref) },
                markDb = { c, key -> db.markRigDeleted(c, key) },
                onMarked = { c -> if (convId == c) rigDeleted = true },
                )
                """,
            ),
            norm(call),
        )
        // Rev. 2 (P2-CD2a): the whole catch, line for line (comments aside): nothing before the
        // call can skip it (an early return on Stop, a condition), and nothing after it.
        val catchStart = ui.lastIndexOf("} catch (e: Exception) {", start)
        val wholeCatch = ui.substring(catchStart, ui.indexOf("} finally {", start))
        assertEquals(
            code(
                """
                } catch (e: Exception) {
                if (!playbackStop.get()) voiceError = safeErrorText(e, "stemme-fejl")
                audioChan.close()
                dk.ternedal.modelrig.logic.ConfirmedDeletion.markAfterFailure(
                err = e,
                conv = voiceConv,
                rigKey = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(voiceBaseAtStart, voiceTokenAtStart).key,
                ref = { c -> db.conversationRef(c) },
                confirm = { ref -> dk.ternedal.modelrig.net.ConversationClient(voiceBaseAtStart, voiceTokenAtStart).confirmGone(ref) },
                markDb = { c, key -> db.markRigDeleted(c, key) },
                onMarked = { c -> if (convId == c) rigDeleted = true },
                )
                """,
            ),
            code(wholeCatch),
        )
        // The turn's conversation and rig come from the screen when the turn starts, on the UI
        // thread, before anything else in the turn.
        val turn = ui.substring(ui.indexOf("fun runVoiceTurn(wav: ByteArray) {"))
        assertTrue(
            code(turn.substring(0, turn.indexOf("val navigationRevisionAtVoiceStart"))) ==
                code("fun runVoiceTurn(wav: ByteArray) {\nval conversationAtVoiceStart = convId\n"),
        )
        // Rev. 3 (N3): the turn catches exactly these, in this order: no earlier catch (for a
        // ConversationGoneException or a supertype) can take the error past the pinned one.
        val turnBody = turn.substring(0, turn.indexOf("\n    fun ", 1).let { if (it < 0) turn.length else it })
        assertEquals(
            listOf("CancellationException", "Exception"),
            // N5 (review 6432702273): any valid layout (`catch (e : X)`, line breaks, a type with
            // a package or generics) is read, so a catch cannot hide behind formatting.
            catchTypes(turnBody),
        )
        assertEquals("one start for the turn's conversation", 1, Regex("""\bconversationAtVoiceStart = """).findAll(ui).count())
        // Two marks: the voice turn (above) and the tool card's decision (below); no third path.
        assertEquals("two marks, no third path", 2, Regex("""ConfirmedDeletion\.mark(AfterFailure)?\(""").findAll(ui).count())
        // The turn's own conversation and rig: fixed when the turn starts, and only the turn sets them.
        assertTrue(ui.contains("val voiceBaseAtStart = store.baseUrl ?: \"\"\n        val voiceTokenAtStart = store.token\n"))
        assertTrue(ui.contains("var voiceConv = conversationAtVoiceStart\n"))
        assertEquals(listOf("voiceConv = made"), Regex("""(?<!var )\bvoiceConv = \w+""").findAll(ui).map { it.value }.toList())
    }

    /**
     * U1-S3f follow-up (parity with #2663 P2.1): the tool card's decision marks a confirmed
     * deletion of the conversation that proposed the card, on the card's own rig. Pinned exactly,
     * comments aside, so the error, the conversation or the rig cannot be swapped.
     */
    @Test
    fun theCardsDecisionMarksAConfirmedDeletion() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val confirm = ui.indexOf(".toolsConfirm(cid, approve, record = cardOwner.record)")
        assertTrue(confirm > 0)
        val start = ui.indexOf("r.exceptionOrNull()?.let { err ->", confirm)
        assertTrue("right after the decision", start > 0 && start < ui.indexOf("} finally {", confirm))
        val block = ui.substring(start, ui.indexOf("} finally {", start))
        fun code(t: String) = t.lines().map { it.trim() }.filter { it.isNotEmpty() && !it.startsWith("//") }.joinToString("\n")
        assertEquals(
            code(
                """
                r.exceptionOrNull()?.let { err ->
                dk.ternedal.modelrig.logic.ConfirmedDeletion.markAfterFailure(
                err = err,
                conv = ownerConv,
                rigKey = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(cardOwner.rigBase, cardOwner.rigToken).key,
                ref = { c -> db.conversationRef(c) },
                confirm = { ref -> dk.ternedal.modelrig.net.ConversationClient(cardOwner.rigBase, cardOwner.rigToken).confirmGone(ref) },
                markDb = { c, key -> db.markRigDeleted(c, key) },
                onMarked = { c -> if (convId == c) rigDeleted = true },
                )
                }
                """,
            ),
            code(block),
        )
        // The card's conversation: the owner fixed when the decision starts.
        assertTrue(ui.contains("val ownerConv = cardOwner.conversation\n"))
    }

    /** The types a source's `catch` clauses name, in order, whatever their layout (N5). */
    private fun catchTypes(src: String): List<String> =
        Regex("""\bcatch\s*\(\s*\w+\s*:\s*([\w.<>?, ]+?)\s*\)""").findAll(src).map { it.groupValues[1].substringAfterLast('.') }.toList()

    /** N5: the reader of catch clauses is not fooled by layout. */
    @Test
    fun catchClausesAreReadWhateverTheirLayout() {
        val src = """
            } catch (e: CancellationException) {
            } catch (e : dk.ternedal.modelrig.net.ConversationGoneException) {
            } catch(
                e:RuntimeException
            ) {
            } catch (e: Exception) {
        """
        assertEquals(listOf("CancellationException", "ConversationGoneException", "RuntimeException", "Exception"), catchTypes(src))
    }
}
