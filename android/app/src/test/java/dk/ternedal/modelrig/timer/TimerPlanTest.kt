package dk.ternedal.modelrig.timer

import dk.ternedal.modelrig.logic.TimerPlan
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** #2166 A: the decisions and the words, without Android. */
class TimerPlanTest {
    private val t = TimerPlan.Active("a".repeat(32), "pasta", 300, 1_300_000)

    @Test
    fun `never twice and never past the cap`() {
        assertEquals(TimerPlan.Outcome.Duplicate, TimerPlan.admit("x", listOf("x"), 0))
        assertTrue(TimerPlan.admit("y", listOf("x"), TimerPlan.MAX_ACTIVE) is TimerPlan.Outcome.Failed)
        assertNull(TimerPlan.admit("y", listOf("x"), 0))
    }

    @Test
    fun `seen list is bounded and moves a repeat to the end`() {
        val seen = (0 until TimerPlan.MAX_SEEN).map { "$it" }
        val next = TimerPlan.remember(seen, "new")
        assertEquals(TimerPlan.MAX_SEEN, next.size)
        assertEquals("new", next.last())
        assertEquals(listOf("b", "a"), TimerPlan.remember(listOf("a", "b"), "a"))
    }

    @Test
    fun `restore splits ahead from expired`() {
        val past = t.copy(actionId = "b".repeat(32), fireAtMs = 1_000)
        val (ahead, expired) = TimerPlan.restore(listOf(t, past), nowMs = 1_200_000)
        assertEquals(listOf(t), ahead)
        assertEquals(listOf(past), expired)
        assertEquals(301_000L + 1_000, TimerPlan.fireAt(1_000, 301))
    }

    @Test
    fun `exact Danish durations`() {
        assertEquals("1 time 5 minutter 5 sekunder", TimerPlan.duration(3905))
        assertEquals("1 minut", TimerPlan.duration(60))
        assertEquals("24 timer", TimerPlan.duration(86_400))
    }

    @Test
    fun `only a set timer is called set`() {
        val set = TimerPlan.text(TimerPlan.Outcome.Set(t, exact = true), 300, "pasta")
        assertTrue(set.contains("Timer sat") && set.contains("5 minutter") && set.contains("pasta"))
        assertTrue(TimerPlan.text(TimerPlan.Outcome.Set(t, exact = false), 300, "").contains("lidt for sent"))
        for (o in listOf(TimerPlan.Outcome.NotificationsOff, TimerPlan.Outcome.Failed("SecurityException"),
                         TimerPlan.Outcome.Failed("too_many_timers"))) {
            val s = TimerPlan.text(o, 300, "pasta")
            assertTrue(s, s.contains("IKKE sat"))
            assertFalse(s, s.contains("Timer sat"))
        }
        assertTrue(TimerPlan.text(TimerPlan.Outcome.Duplicate, 300, "").contains("allerede sat"))
    }
}
