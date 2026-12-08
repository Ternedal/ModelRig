package dk.ternedal.modelrig.timer

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.logic.TimerPlan
import dk.ternedal.modelrig.net.TimerAction
import org.json.JSONArray
import org.json.JSONObject

/**
 * #2166 (option A): countdown timers on THIS phone, rung by its own AlarmManager.
 *
 * Order of truth for [set]: admit (no duplicate action_id, under the cap) ->
 * notifications can show -> persist (commit, synchronous) -> the OS accepts the
 * alarm -> only then remember the id and say "sat". If the OS throws, the
 * persisted entry is removed again and the outcome says no timer rings.
 *
 * The state is a small SharedPreferences file: the active timers (wall-clock fire
 * time) for restore after a reboot or an app update, and the last action ids acted
 * on so a replayed turn cannot set a second timer. The label is the user's text
 * and never reaches a log line.
 */
object KalivTimers {
    const val CHANNEL_RING = "kaliv_timer_ring"
    const val CHANNEL_COUNTDOWN = "kaliv_timer_countdown"
    const val ACTION_FIRE = "dk.ternedal.modelrig.timer.FIRE"
    const val ACTION_CANCEL = "dk.ternedal.modelrig.timer.CANCEL"
    const val ACTION_STOP = "dk.ternedal.modelrig.timer.STOP"
    const val EXTRA_ID = "action_id"
    private const val PREFS = "kaliv_timers"
    private const val KEY_ACTIVE = "active"
    private const val KEY_SEEN = "seen"
    private val lock = Any()

    fun set(context: Context, action: TimerAction, nowMs: Long = System.currentTimeMillis()): TimerPlan.Outcome {
        val app = context.applicationContext
        synchronized(lock) {
            val active = readActive(app)
            TimerPlan.admit(action.actionId, readSeen(app), active.size)?.let { return it }
            ensureChannels(app)
            if (!canNotify(app)) return TimerPlan.Outcome.NotificationsOff
            val timer = TimerPlan.Active(action.actionId, action.label, action.durationS,
                TimerPlan.fireAt(nowMs, action.durationS))
            if (!writeActive(app, active + timer)) return TimerPlan.Outcome.Failed("storage")
            val exact = try {
                arm(app, timer)
            } catch (e: Exception) {
                writeActive(app, active)
                return TimerPlan.Outcome.Failed(e.javaClass.simpleName.ifEmpty { "Exception" })
            }
            writeSeen(app, TimerPlan.remember(readSeen(app), action.actionId))
            postCountdown(app, timer)
            return TimerPlan.Outcome.Set(timer, exact)
        }
    }

    /** Cancel before it rings. False if it was not active (already rung or cancelled). */
    fun cancel(context: Context, actionId: String): Boolean {
        val app = context.applicationContext
        synchronized(lock) {
            val active = readActive(app)
            val hit = active.firstOrNull { it.actionId == actionId } ?: return false
            alarms(app).cancel(firePending(app, hit.actionId))
            writeActive(app, active - hit)
            notifications(app).cancel(notificationId(actionId))
            return true
        }
    }

    fun active(context: Context): List<TimerPlan.Active> = synchronized(lock) { readActive(context.applicationContext) }

    /** The alarm fired: the timer is no longer active, and it rings until stopped. */
    fun fired(context: Context, actionId: String) {
        val app = context.applicationContext
        val timer = synchronized(lock) {
            val active = readActive(app)
            val hit = active.firstOrNull { it.actionId == actionId } ?: return
            writeActive(app, active - hit)
            hit
        }
        ensureChannels(app)
        notifications(app).notify(notificationId(timer.actionId), ringing(app, timer, expiredWhileOff = false))
    }

    /** After BOOT_COMPLETED or an app update: re-arm what is still ahead, report what ran out while off. */
    fun restore(context: Context, nowMs: Long = System.currentTimeMillis()) {
        val app = context.applicationContext
        val (ahead, expired) = synchronized(lock) {
            val split = TimerPlan.restore(readActive(app), nowMs)
            writeActive(app, split.first)
            split
        }
        ensureChannels(app)
        for (t in ahead) {
            try {
                arm(app, t)
                postCountdown(app, t)
            } catch (_: Exception) {
                synchronized(lock) { writeActive(app, readActive(app).filter { it.actionId != t.actionId }) }
                notifications(app).notify(notificationId(t.actionId), ringing(app, t, expiredWhileOff = true))
            }
        }
        for (t in expired) notifications(app).notify(notificationId(t.actionId), ringing(app, t, expiredWhileOff = true))
    }

    // --- OS ---------------------------------------------------------------------------

    /** True when the alarm is exact. Throws when the OS refuses: the caller reports it. */
    private fun arm(app: Context, t: TimerPlan.Active): Boolean {
        val am = alarms(app)
        val pi = firePending(app, t.actionId)
        val exactAllowed = Build.VERSION.SDK_INT < Build.VERSION_CODES.S || am.canScheduleExactAlarms()
        return if (exactAllowed) {
            am.setAlarmClock(AlarmManager.AlarmClockInfo(t.fireAtMs, openApp(app)), pi)
            true
        } else {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, t.fireAtMs, pi)
            false
        }
    }

    private fun canNotify(app: Context): Boolean {
        val nm = notifications(app)
        if (!nm.areNotificationsEnabled()) return false
        val ring = nm.getNotificationChannel(CHANNEL_RING) ?: return false
        return ring.importance != NotificationManager.IMPORTANCE_NONE
    }

    fun ensureChannels(context: Context) {
        val nm = notifications(context.applicationContext)
        if (nm.getNotificationChannel(CHANNEL_RING) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_RING, "Timere der ringer", NotificationManager.IMPORTANCE_HIGH).apply {
                    description = "En timer Kaliv har sat på denne telefon, når den er færdig."
                    setSound(
                        RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM),
                        AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
                    )
                    enableVibration(true)
                },
            )
        }
        if (nm.getNotificationChannel(CHANNEL_COUNTDOWN) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_COUNTDOWN, "Timere der tæller ned", NotificationManager.IMPORTANCE_LOW).apply {
                    description = "Viser en kørende timer, så den kan annulleres."
                    setSound(null, null)
                },
            )
        }
    }

    private fun title(t: TimerPlan.Active): String =
        "Timer: ${TimerPlan.duration(t.durationS)}" + if (t.label.isEmpty()) "" else " · ${t.label}"

    private fun postCountdown(app: Context, t: TimerPlan.Active) {
        val n = Notification.Builder(app, CHANNEL_COUNTDOWN)
            .setSmallIcon(R.drawable.ic_kaliv_clock)
            .setContentTitle(title(t))
            .setContentText("Ringer på denne telefon")
            .setWhen(t.fireAtMs)
            .setShowWhen(true)
            .setUsesChronometer(true)
            .setChronometerCountDown(true)
            .setOngoing(true)
            .setContentIntent(openApp(app))
            .addAction(Notification.Action.Builder(null, "Annullér", actionPending(app, ACTION_CANCEL, t.actionId)).build())
            .build()
        notifications(app).notify(notificationId(t.actionId), n)
    }

    private fun ringing(app: Context, t: TimerPlan.Active, expiredWhileOff: Boolean): Notification {
        val b = Notification.Builder(app, CHANNEL_RING)
            .setSmallIcon(R.drawable.ic_kaliv_clock)
            .setContentTitle(if (expiredWhileOff) "Timeren udløb, mens telefonen var slukket" else "Tiden er gået")
            .setContentText(title(t))
            .setCategory(Notification.CATEGORY_ALARM)
            .setAutoCancel(true)
            .setContentIntent(openApp(app))
        if (!expiredWhileOff) {
            b.addAction(Notification.Action.Builder(null, "Stop", actionPending(app, ACTION_STOP, t.actionId)).build())
        }
        val n = b.build()
        // Rings until stopped, like a kitchen timer. A late notice after a reboot does not.
        if (!expiredWhileOff) n.flags = n.flags or Notification.FLAG_INSISTENT
        return n
    }

    private fun alarms(c: Context) = c.getSystemService(AlarmManager::class.java)
    private fun notifications(c: Context) = c.getSystemService(NotificationManager::class.java)
    fun notificationId(actionId: String): Int = 0x71_0000 + (actionId.hashCode() and 0xFFFF)

    private fun timerUri(actionId: String) = Uri.parse("kaliv-timer://$actionId")

    private fun firePending(app: Context, actionId: String): PendingIntent =
        actionPending(app, ACTION_FIRE, actionId)

    private fun actionPending(app: Context, action: String, actionId: String): PendingIntent =
        PendingIntent.getBroadcast(
            app, 0,
            Intent(app, TimerAlarmReceiver::class.java).setAction(action).setData(timerUri(actionId))
                .putExtra(EXTRA_ID, actionId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

    private fun openApp(app: Context): PendingIntent =
        PendingIntent.getActivity(
            app, 0, Intent(app, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

    // --- storage ------------------------------------------------------------------------

    private fun prefs(app: Context) = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun readActive(app: Context): List<TimerPlan.Active> {
        val raw = prefs(app).getString(KEY_ACTIVE, null) ?: return emptyList()
        return try {
            val a = JSONArray(raw)
            (0 until a.length()).mapNotNull { i ->
                val o = a.optJSONObject(i) ?: return@mapNotNull null
                val id = o.optString("id")
                if (!dk.ternedal.modelrig.net.ClientActionContract.isActionId(id)) return@mapNotNull null
                TimerPlan.Active(id, o.optString("label"), o.optInt("duration_s"), o.optLong("fire_at_ms"))
            }
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun writeActive(app: Context, active: List<TimerPlan.Active>): Boolean {
        val a = JSONArray()
        active.forEach {
            a.put(JSONObject().put("id", it.actionId).put("label", it.label)
                .put("duration_s", it.durationS).put("fire_at_ms", it.fireAtMs))
        }
        return prefs(app).edit().putString(KEY_ACTIVE, a.toString()).commit()
    }

    private fun readSeen(app: Context): List<String> {
        val raw = prefs(app).getString(KEY_SEEN, null) ?: return emptyList()
        return try {
            val a = JSONArray(raw)
            (0 until a.length()).map { a.optString(it) }
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun writeSeen(app: Context, seen: List<String>) {
        prefs(app).edit().putString(KEY_SEEN, JSONArray(seen).toString()).commit()
    }
}
