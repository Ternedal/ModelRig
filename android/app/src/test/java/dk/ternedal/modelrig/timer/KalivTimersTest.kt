package dk.ternedal.modelrig.timer

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import dk.ternedal.modelrig.logic.TimerPlan
import dk.ternedal.modelrig.net.TimerAction
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.ShadowAlarmManager

/** #2166 A: the phone's own AlarmManager rings; "sat" only after the OS accepted it. */
@RunWith(RobolectricTestRunner::class)
class KalivTimersTest {
    private val context: Context get() = RuntimeEnvironment.getApplication()
    private val am get() = context.getSystemService(AlarmManager::class.java)
    private val nm get() = context.getSystemService(NotificationManager::class.java)
    private val id = "0123456789abcdef0123456789abcdef"
    private val other = "fedcba9876543210fedcba9876543210"
    private val t0 = TimerPlan.Now(wallMs = 1_000_000, elapsedMs = 50_000, boot = 3)

    @Before
    fun exactAllowed() {
        ShadowAlarmManager.setCanScheduleExactAlarms(true)
    }

    private fun notif(actionId: String): Notification? =
        nm.activeNotifications.firstOrNull { it.tag == actionId && it.id == KalivTimers.NOTIFICATION_ID }?.notification

    private fun later(ms: Long, wallJump: Long = 0) = t0.copy(wallMs = t0.wallMs + ms + wallJump, elapsedMs = t0.elapsedMs + ms)

    @Test
    fun `an approved timer is armed at the monotonic deadline and shows a countdown with cancel`() {
        val out = KalivTimers.set(context, TimerAction(id, 300, "pasta"), t0)
        assertTrue(out is TimerPlan.Outcome.Set && out.exact && out.audible && out.countdownShown)
        assertEquals(1_300_000L, am.nextAlarmClock?.triggerTime)
        assertEquals(listOf(id), KalivTimers.active(context).map { it.actionId })
        assertEquals(listOf(id), KalivTimers.activeFlow.value.map { it.actionId })
        val n = notif(id)
        assertTrue(n != null && n.channelId == KalivTimers.CHANNEL_COUNTDOWN)
        assertEquals("Annullér", n!!.actions.single().title)
    }

    @Test
    fun `without exact alarms it is still set on the monotonic clock, and says it may be late`() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        val out = KalivTimers.set(context, TimerAction(id, 300, ""), t0)
        assertTrue(out is TimerPlan.Outcome.Set && !out.exact)
        assertNull(am.nextAlarmClock)
        val a = shadowOf(am).scheduledAlarms.single()
        assertEquals(AlarmManager.ELAPSED_REALTIME_WAKEUP, a.type)
    }

    @Test
    fun `replay is a duplicate while active, after cancel and after it rang`() {
        KalivTimers.set(context, TimerAction(id, 300, ""), t0)
        assertEquals(TimerPlan.Outcome.Duplicate, KalivTimers.set(context, TimerAction(id, 300, ""), t0))
        KalivTimers.cancel(context, id)
        assertEquals(TimerPlan.Outcome.Duplicate, KalivTimers.set(context, TimerAction(id, 300, ""), later(1_000)))
        KalivTimers.set(context, TimerAction(other, 60, ""), t0)
        KalivTimers.fired(context, other, later(60_000))
        assertEquals(TimerPlan.Outcome.Duplicate, KalivTimers.set(context, TimerAction(other, 60, ""), later(61_000)))
        assertTrue(KalivTimers.active(context).isEmpty())
    }

    @Test
    fun `a crash between commit and alarm is recovered at the stored deadline, never reset`() {
        KalivTimers.set(context, TimerAction(id, 300, ""), t0)
        shadowOf(am).scheduledAlarms.toList().forEach { a -> a.operation?.let { am.cancel(it) } } // the alarm was lost
        assertEquals(TimerPlan.Outcome.Duplicate, KalivTimers.set(context, TimerAction(id, 300, ""), later(100_000)))
        KalivTimers.recover(context, later(100_000))
        assertEquals(later(100_000).wallMs + 200_000, am.nextAlarmClock?.triggerTime)
        assertEquals(1, KalivTimers.active(context).size)
    }

    @Test
    fun `notifications off means no timer at all, and the id is not burned`() {
        shadowOf(nm).setNotificationsEnabled(false)
        assertEquals(TimerPlan.Outcome.NotificationsOff, KalivTimers.set(context, TimerAction(id, 300, ""), t0))
        assertTrue(shadowOf(am).scheduledAlarms.isEmpty() && am.nextAlarmClock == null)
        assertTrue(KalivTimers.active(context).isEmpty())
        shadowOf(nm).setNotificationsEnabled(true)
        assertTrue(KalivTimers.set(context, TimerAction(id, 300, ""), t0) is TimerPlan.Outcome.Set)
    }

    @Test
    fun `colliding hashes never share a notification`() {
        val a = "00000000000000000000000000000000"
        val b = "00000000000000000000000000002662"
        KalivTimers.set(context, TimerAction(a, 300, ""), t0)
        KalivTimers.set(context, TimerAction(b, 300, ""), t0)
        assertTrue(notif(a) != null && notif(b) != null)
        KalivTimers.cancel(context, a)
        assertNull(notif(a))
        assertTrue("cancelling one leaves the other", notif(b) != null)
    }

    @Test
    fun `cancel before it rings removes alarm, state and countdown`() {
        KalivTimers.set(context, TimerAction(id, 300, ""), t0)
        assertTrue(KalivTimers.cancel(context, id))
        assertNull(am.nextAlarmClock)
        assertTrue(KalivTimers.active(context).isEmpty())
        assertNull(notif(id))
        assertFalse("twice is a no-op", KalivTimers.cancel(context, id))
        KalivTimers.fired(context, id, later(300_000))
        assertNull("a cancelled timer never rings", notif(id))
    }

    @Test
    fun `cancel then recover never re-arms the cancelled timer`() {
        KalivTimers.set(context, TimerAction(id, 300, ""), t0)
        KalivTimers.cancel(context, id)
        KalivTimers.recover(context, later(1_000))
        assertNull(am.nextAlarmClock)
        assertTrue(KalivTimers.active(context).isEmpty())
    }

    @Test
    fun `firing rings insistently on the alarm channel until stopped`() {
        KalivTimers.set(context, TimerAction(id, 60, "æg"), t0)
        KalivTimers.fired(context, id, later(60_000))
        val n = notif(id)!!
        assertEquals(KalivTimers.CHANNEL_RING, n.channelId)
        assertTrue(n.flags and Notification.FLAG_INSISTENT != 0)
        assertEquals(Notification.CATEGORY_ALARM, n.category)
        assertTrue(KalivTimers.active(context).isEmpty())
        TimerAlarmReceiver().onReceive(context, Intent(KalivTimers.ACTION_STOP).putExtra(KalivTimers.EXTRA_ID, id))
        assertNull(notif(id))
    }

    @Test
    fun `an alarm that fires early after a wall clock jump is re-armed, not rung`() {
        KalivTimers.set(context, TimerAction(id, 300, ""), t0)
        val jumped = later(10_000, wallJump = 290_000) // wall says it is time; 10 s have really passed
        KalivTimers.fired(context, id, jumped)
        assertNull("no ring", notif(id)?.takeIf { it.channelId == KalivTimers.CHANNEL_RING })
        assertEquals(1, KalivTimers.active(context).size)
        assertEquals(jumped.wallMs + 290_000, am.nextAlarmClock?.triggerTime)
    }

    @Test
    fun `a malformed id from an intent does nothing`() {
        KalivTimers.set(context, TimerAction(id, 60, ""), t0)
        TimerAlarmReceiver().onReceive(context, Intent(KalivTimers.ACTION_CANCEL).putExtra(KalivTimers.EXTRA_ID, "../x"))
        assertEquals(1, KalivTimers.active(context).size)
    }

    @Test
    fun `after a reboot ahead is re-armed by wall time and expired is reported without ringing`() {
        KalivTimers.set(context, TimerAction(id, 600, ""), t0)
        KalivTimers.set(context, TimerAction(other, 60, ""), t0)
        shadowOf(am).scheduledAlarms.toList().forEach { a -> a.operation?.let { am.cancel(it) } } // a reboot drops alarms
        val rebooted = TimerPlan.Now(wallMs = t0.wallMs + 100_000, elapsedMs = 2_000, boot = 4)
        KalivTimers.recover(context, rebooted)
        assertEquals(listOf(id), KalivTimers.active(context).map { it.actionId })
        assertEquals(rebooted.wallMs + 500_000, am.nextAlarmClock?.triggerTime)
        val late = notif(other)!!
        assertEquals(KalivTimers.CHANNEL_RING, late.channelId)
        assertTrue("a late notice does not ring forever", late.flags and Notification.FLAG_INSISTENT == 0)
    }
}
