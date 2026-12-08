package dk.ternedal.modelrig.timer

import dk.ternedal.modelrig.logic.TimerPlan
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** #2166 A: the decisions and the words, without Android. */
class TimerPlanTest {
    private val now = TimerPlan.Now(wallMs = 1_000_000, elapsedMs = 50_000, boot = 7)
    private val t = TimerPlan.newTimer("a".repeat(32), "pasta", 300, now)

    @Test
    fun `never an active or seen id, never past the caps`() {
        assertEquals(TimerPlan.Outcome.Duplicate, TimerPlan.admit(t.actionId, emptyList(), listOf(t)))
        assertEquals(TimerPlan.Outcome.Duplicate, TimerPlan.admit("x", listOf(TimerPlan.Seen("x", 0)), emptyList()))
        assertTrue(TimerPlan.admit("y", emptyList(), List(TimerPlan.MAX_ACTIVE) { t.copy(actionId = "$it") })
            is TimerPlan.Outcome.Failed)
        assertTrue(TimerPlan.admit("y", List(TimerPlan.MAX_SEEN) { TimerPlan.Seen("$it", 0) }, emptyList())
            is TimerPlan.Outcome.Failed)
        assertNull(TimerPlan.admit("y", emptyList(), emptyList()))
    }

    @Test
    fun `replay horizon is explicit and survives a clock set back`() {
        val seen = listOf(TimerPlan.Seen("old", 0), TimerPlan.Seen("recent", 999_000), TimerPlan.Seen("future", 9_000_000))
        val kept = TimerPlan.prune(seen, nowWallMs = TimerPlan.SEEN_HORIZON_MS + 500_000).map { it.actionId }
        assertEquals(listOf("recent", "future"), kept)
    }

    @Test
    fun `the deadline is monotonic within a boot - a wall clock jump changes nothing`() {
        val jumped = now.copy(wallMs = now.wallMs + 3_600_000, elapsedMs = now.elapsedMs + 60_000)
        assertEquals(240_000L, TimerPlan.remainingMs(t, jumped))
        assertEquals(jumped.wallMs + 240_000, TimerPlan.wallTrigger(t, jumped))
        val back = now.copy(wallMs = now.wallMs - 3_600_000, elapsedMs = now.elapsedMs + 60_000)
        assertEquals(240_000L, TimerPlan.remainingMs(t, back))
    }

    @Test
    fun `an alarm that fires early because the clock jumped forward is not a ring`() {
        val early = now.copy(wallMs = now.wallMs + 300_000, elapsedMs = now.elapsedMs + 10_000)
        assertTrue(TimerPlan.firedEarly(t, early))
        assertFalse(TimerPlan.firedEarly(t, now.copy(elapsedMs = now.elapsedMs + 299_500)))
    }

    @Test
    fun `after a reboot the wall clock is the reference, and ahead is moved onto the new boot`() {
        val other = TimerPlan.newTimer("b".repeat(32), "", 60, now)
        val rebooted = TimerPlan.Now(wallMs = now.wallMs + 120_000, elapsedMs = 5_000, boot = 8)
        val (ahead, expired) = TimerPlan.restore(listOf(t, other), rebooted)
        assertEquals(listOf(t.actionId), ahead.map { it.actionId })
        assertEquals(listOf(other.actionId), expired.map { it.actionId })
        val r = ahead.single()
        assertEquals(8, r.boot)
        assertEquals(5_000L + 180_000, r.fireAtElapsedMs)
        assertEquals(180_000L, TimerPlan.remainingMs(r, rebooted))
    }

    @Test
    fun `silent and blocked channels are told apart from an audible one`() {
        assertEquals(TimerPlan.Audio.AUDIBLE, TimerPlan.audio(true, 4, true))
        assertEquals(TimerPlan.Audio.AUDIBLE, TimerPlan.audio(true, 3, true))
        assertEquals(TimerPlan.Audio.SILENT, TimerPlan.audio(true, 2, true))
        assertEquals(TimerPlan.Audio.SILENT, TimerPlan.audio(true, 4, false))
        assertEquals(TimerPlan.Audio.BLOCKED, TimerPlan.audio(true, 0, true))
        assertEquals(TimerPlan.Audio.BLOCKED, TimerPlan.audio(true, null, true))
        assertEquals(TimerPlan.Audio.BLOCKED, TimerPlan.audio(false, 4, true))
    }

    @Test
    fun `exact Danish durations and clock`() {
        assertEquals("1 time 5 minutter 5 sekunder", TimerPlan.duration(3905))
        assertEquals("1 minut", TimerPlan.duration(60))
        assertEquals("4:59", TimerPlan.clock(298_500))
        assertEquals("0:00", TimerPlan.clock(-5))
    }

    @Test
    fun `only a set timer is called set, and a silent one says so`() {
        val set = TimerPlan.text(TimerPlan.Outcome.Set(t, exact = true, audible = true, countdownShown = true), 300, "pasta")
        assertTrue(set.contains("Timer sat") && set.contains("5 minutter") && set.contains("pasta"))
        assertFalse(set.contains("lydløs"))
        val silent = TimerPlan.text(TimerPlan.Outcome.Set(t, exact = true, audible = false, countdownShown = false), 300, "")
        assertTrue(silent.contains("ingen lyd") && silent.contains("annullér den i Kaliv"))
        assertTrue(TimerPlan.text(TimerPlan.Outcome.Set(t, false, true, true), 300, "").contains("lidt for sent"))
        for (o in listOf(TimerPlan.Outcome.NotificationsOff, TimerPlan.Outcome.Failed("SecurityException"),
                         TimerPlan.Outcome.Failed("too_many_timers"), TimerPlan.Outcome.Failed("storage"))) {
            val s = TimerPlan.text(o, 300, "pasta")
            assertTrue(s, s.contains("IKKE sat"))
            assertFalse(s, s.contains("Timer sat"))
        }
        assertTrue(TimerPlan.text(TimerPlan.Outcome.Duplicate, 300, "").contains("allerede sat"))
    }
}
