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
        assertEquals(TimerPlan.Outcome.Duplicate, TimerPlan.admit("x", listOf(TimerPlan.Seen("x", 0, 7)), emptyList()))
        assertTrue(TimerPlan.admit("y", emptyList(), List(TimerPlan.MAX_ACTIVE) { t.copy(actionId = "$it") })
            is TimerPlan.Outcome.Failed)
        assertTrue(TimerPlan.admit("y", List(TimerPlan.MAX_SEEN) { TimerPlan.Seen("$it", 0, 7) }, emptyList())
            is TimerPlan.Outcome.Failed)
        assertNull(TimerPlan.admit("y", emptyList(), emptyList()))
    }

    @Test
    fun `replay guard ages on the monotonic clock only`() {
        val seen = listOf(TimerPlan.seen("x", now))
        val wallJump = now.copy(wallMs = now.wallMs + 10 * TimerPlan.SEEN_HORIZON_MS)
        assertEquals("a wall clock set forward never ages an id", listOf("x"), TimerPlan.prune(seen, wallJump).map { it.actionId })
        val aged = now.copy(elapsedMs = now.elapsedMs + TimerPlan.SEEN_HORIZON_MS)
        assertTrue(TimerPlan.prune(seen, aged).isEmpty())
        assertEquals(listOf("x"), TimerPlan.prune(seen, now.copy(elapsedMs = now.elapsedMs + TimerPlan.SEEN_HORIZON_MS - 1))
            .map { it.actionId })
    }

    @Test
    fun `ids from an earlier boot are kept by count, never by a clock, and never block`() {
        val old = List(TimerPlan.MAX_SEEN) { TimerPlan.Seen("old$it", 0, boot = 1) }
        val rebooted = TimerPlan.Now(wallMs = Long.MAX_VALUE / 2, elapsedMs = 10, boot = 2)
        val pruned = TimerPlan.prune(old + TimerPlan.seen("new", rebooted), rebooted)
        assertEquals(TimerPlan.MAX_SEEN - 1, pruned.size)
        assertEquals("new", pruned.last().actionId)
        assertEquals("the newest earlier ids survive", "old${TimerPlan.MAX_SEEN - 1}", pruned[pruned.size - 2].actionId)
        assertNull("a full guard of old ids still admits", TimerPlan.admit("y", pruned, emptyList()))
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
        val dup = TimerPlan.text(TimerPlan.Outcome.Duplicate, 300, "")
        assertTrue(dup.contains("allerede behandlet") && !dup.contains("allerede sat"))
        assertTrue(TimerPlan.text(TimerPlan.Outcome.Failed("too_many_recent"), 300, "").contains("48 timer"))
    }
}
