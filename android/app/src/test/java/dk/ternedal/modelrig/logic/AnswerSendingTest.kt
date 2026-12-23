package dk.ternedal.modelrig.logic

import okhttp3.Call
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The turn's status against Stop, with the UI thread's queue in the test's hands. */
class AnswerSendingTest {
    private val plan = TurnRouter.plan(TurnInput("rig", false, false, hasCloudKey = false, allowRagCloud = false))
    private val stop = RecordedRigTurn.Stop()
    private val uiQueue = ArrayDeque<() -> Unit>()
    private var status = TurnStatus.PREPARING
    private var current = true
    private val registered = mutableListOf<Call>()
    private val sending = AnswerSending(plan, stop, { current }, { uiQueue.addLast(it) }, { status = it(status) })
    private val hook = sending.sent { registered += it; stop.register(it) }

    private fun call(): Call = OkHttpClient().newCall(Request.Builder().url("http://127.0.0.1:9/").build())
    private fun runUi() { while (uiQueue.isNotEmpty()) uiQueue.removeFirst()() }

    @Test
    fun aSentRequestIsRegisteredAndThenShown() {
        val call = call()
        hook(call)
        assertEquals(listOf(call), registered)
        assertEquals("nothing changes off the UI thread", TurnStatus.PREPARING, status)
        runUi()
        assertEquals(TurnStatus.THINKING, status)
    }

    @Test
    fun stopBetweenTheRequestAndItsUpdateWins() {
        val call = call()
        hook(call)
        assertEquals("the update is planned", 1, uiQueue.size)
        stop.stop()
        runUi()
        assertTrue(call.isCanceled())
        assertEquals(TurnStatus.PREPARING, status)
    }

    @Test
    fun aRequestAfterStopIsNeverShown() {
        stop.stop()
        hook(call())
        runUi()
        assertEquals(TurnStatus.PREPARING, status)
    }

    @Test
    fun aCallCancelledOnItsOwnIsNotShown() {
        val call = call()
        hook(call)
        call.cancel()
        runUi()
        assertEquals(TurnStatus.PREPARING, status)
    }

    @Test
    fun aTurnThatIsOverOrOffScreenChangesNothing() {
        hook(call())
        sending.phase("tool_run")
        current = false
        runUi()
        assertEquals(TurnStatus.PREPARING, status)
    }

    @Test
    fun aNamedPhaseShowsUntilStopAndSurvivesASecondCall() {
        val named = "tool_run"
        hook(call())
        sending.phase(named)
        hook(call())
        sending.phase("a phase of a newer rig")
        runUi()
        assertEquals(TurnStatus.TOOLS, status)
        status = TurnStatus.THINKING
        sending.phase(named)
        stop.stop()
        runUi()
        assertEquals(TurnStatus.THINKING, status)
    }
}
