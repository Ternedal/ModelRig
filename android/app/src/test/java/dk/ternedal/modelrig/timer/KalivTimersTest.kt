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

    @Before
    fun exactAllowed() {
        ShadowAlarmManager.setCanScheduleExactAlarms(true)
    }

    private fun notif(actionId: String): Notification? =
        nm.activeNotifications.firstOrNull { it.id == KalivTimers.notificationId(actionId) }?.notification

    @Test
    fun `an approved timer is armed at the exact time and shows a countdown with cancel`() {
        val out = KalivTimers.set(context, TimerAction(id, 300, "pasta"), nowMs = 1_000_000)
        assertTrue(out is TimerPlan.Outcome.Set && out.exact)
        assertEquals(1_300_000L, am.nextAlarmClock?.triggerTime)
        assertEquals(listOf(id), KalivTimers.active(context).map { it.actionId })
        val n = notif(id)
        assertTrue(n != null && n.channelId == KalivTimers.CHANNEL_COUNTDOWN)
        assertEquals("Annullér", n!!.actions.single().title)
    }

    @Test
    fun `without exact alarms it is still set, and says it may be late`() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        val out = KalivTimers.set(context, TimerAction(id, 300, ""))
        assertTrue(out is TimerPlan.Outcome.Set && !out.exact)
        assertNull(am.nextAlarmClock)
        assertEquals(1, shadowOf(am).scheduledAlarms.size)
    }

    @Test
    fun `a replayed action sets nothing new`() {
        KalivTimers.set(context, TimerAction(id, 300, ""))
        assertEquals(TimerPlan.Outcome.Duplicate, KalivTimers.set(context, TimerAction(id, 300, "")))
        assertEquals(1, shadowOf(am).scheduledAlarms.size)
        assertEquals(1, KalivTimers.active(context).size)
    }

    @Test
    fun `notifications off means no timer at all`() {
        shadowOf(nm).setNotificationsEnabled(false)
        assertEquals(TimerPlan.Outcome.NotificationsOff, KalivTimers.set(context, TimerAction(id, 300, "")))
        assertTrue(shadowOf(am).scheduledAlarms.isEmpty())
        assertTrue(KalivTimers.active(context).isEmpty())
        // ...and the id is not burned: once notifications are on, the same approval can still set it.
        shadowOf(nm).setNotificationsEnabled(true)
        assertTrue(KalivTimers.set(context, TimerAction(id, 300, "")) is TimerPlan.Outcome.Set)
    }

    @Test
    fun `cancel before it rings removes alarm, state and countdown`() {
        KalivTimers.set(context, TimerAction(id, 300, ""))
        assertTrue(KalivTimers.cancel(context, id))
        assertTrue(shadowOf(am).scheduledAlarms.isEmpty())
        assertTrue(KalivTimers.active(context).isEmpty())
        assertNull(notif(id))
        assertFalse("twice is a no-op", KalivTimers.cancel(context, id))
    }

    @Test
    fun `firing rings insistently on the alarm channel until stopped`() {
        KalivTimers.set(context, TimerAction(id, 60, "æg"))
        TimerAlarmReceiver().onReceive(context, Intent(KalivTimers.ACTION_FIRE).putExtra(KalivTimers.EXTRA_ID, id))
        val n = notif(id)!!
        assertEquals(KalivTimers.CHANNEL_RING, n.channelId)
        assertTrue(n.flags and Notification.FLAG_INSISTENT != 0)
        assertEquals(Notification.CATEGORY_ALARM, n.category)
        assertTrue(KalivTimers.active(context).isEmpty())
        TimerAlarmReceiver().onReceive(context, Intent(KalivTimers.ACTION_STOP).putExtra(KalivTimers.EXTRA_ID, id))
        assertNull(notif(id))
    }

    @Test
    fun `a malformed id from an intent does nothing`() {
        KalivTimers.set(context, TimerAction(id, 60, ""))
        TimerAlarmReceiver().onReceive(context, Intent(KalivTimers.ACTION_CANCEL).putExtra(KalivTimers.EXTRA_ID, "../x"))
        assertEquals(1, KalivTimers.active(context).size)
    }

    @Test
    fun `after a reboot ahead is re-armed and expired is reported without ringing`() {
        KalivTimers.set(context, TimerAction(id, 600, ""), nowMs = 1_000_000)
        KalivTimers.set(context, TimerAction(other, 60, ""), nowMs = 1_000_000)
        shadowOf(am).scheduledAlarms.toList().forEach { a -> a.operation?.let { am.cancel(it) } }  // a reboot drops alarms
        KalivTimers.restore(context, nowMs = 1_100_000)
        assertEquals(listOf(id), KalivTimers.active(context).map { it.actionId })
        assertEquals(1, shadowOf(am).scheduledAlarms.size)
        val late = notif(other)!!
        assertEquals(KalivTimers.CHANNEL_RING, late.channelId)
        assertTrue("a late notice does not ring forever", late.flags and Notification.FLAG_INSISTENT == 0)
    }
}
