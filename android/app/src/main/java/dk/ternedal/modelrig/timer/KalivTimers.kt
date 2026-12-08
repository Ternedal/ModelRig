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
import android.os.SystemClock
import android.provider.Settings
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.logic.TimerPlan
import dk.ternedal.modelrig.net.ClientActionContract
import dk.ternedal.modelrig.net.TimerAction
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject

/**
 * #2166 (option A): countdown timers on THIS phone, rung by its own AlarmManager.
 *
 * State is ONE SharedPreferences value -- the active timers and the acted-on ids
 * together -- written with a single synchronous commit, so a crash can never leave
 * one updated without the other. Every transition (set, cancel, fire, recover)
 * reads, decides, talks to the OS and writes under one lock: a cancel can never
 * race a restore into re-arming a cancelled timer.
 *
 * Order for [set]: admit (not active, not seen within the replay horizon, under the
 * caps) -> notifications can show -> commit {active + timer, seen + id} -> the OS
 * accepts the alarm -> "sat". If the OS refuses, the previous state is committed
 * back. A crash between the commit and the alarm leaves the timer active and its id
 * seen: a replay is a Duplicate, and [recover] (app start, boot, update, clock change)
 * arms it at its stored deadline -- never a reset.
 *
 * Time: the deadline is monotonic (see [TimerPlan]). AlarmManager.setAlarmClock (the
 * most reliable alarm, through Doze) takes a wall-clock time, so the wall trigger is
 * derived from the monotonic deadline when armed, re-derived on TIME_SET, and an
 * alarm that still fires early (the clock jumped forward) is re-armed instead of rung.
 *
 * Notifications are posted under the full action id as tag with one fixed id, so two
 * timers can never replace or clear each other's notification.
 *
 * The label is the user's text and never reaches a log line.
 */
object KalivTimers {
    const val CHANNEL_RING = "kaliv_timer_ring"
    const val CHANNEL_COUNTDOWN = "kaliv_timer_countdown"
    const val ACTION_FIRE = "dk.ternedal.modelrig.timer.FIRE"
    const val ACTION_CANCEL = "dk.ternedal.modelrig.timer.CANCEL"
    const val ACTION_STOP = "dk.ternedal.modelrig.timer.STOP"
    const val EXTRA_ID = "action_id"
    /** Fixed notification id; the action id is the tag. */
    const val NOTIFICATION_ID = 0x7166
    private const val PREFS = "kaliv_timers"
    private const val KEY_STATE = "state_v2"
    private val lock = Any()

    private data class State(val active: List<TimerPlan.Active>, val seen: List<TimerPlan.Seen>)

    private val _active = MutableStateFlow<List<TimerPlan.Active>>(emptyList())
    /** The running timers, for the in-app list (cancel never depends on a notification). */
    val activeFlow: StateFlow<List<TimerPlan.Active>> = _active

    fun now(context: Context): TimerPlan.Now = TimerPlan.Now(
        wallMs = System.currentTimeMillis(),
        elapsedMs = SystemClock.elapsedRealtime(),
        boot = Settings.Global.getInt(context.applicationContext.contentResolver, Settings.Global.BOOT_COUNT, -1),
    )

    fun set(context: Context, action: TimerAction, now: TimerPlan.Now = now(context)): TimerPlan.Outcome {
        val app = context.applicationContext
        synchronized(lock) {
            val before = read(app)
            val state = before.copy(seen = TimerPlan.prune(before.seen, now.wallMs))
            TimerPlan.admit(action.actionId, state.seen, state.active)?.let { return it }
            ensureChannels(app)
            val audio = audio(app)
            if (audio == TimerPlan.Audio.BLOCKED) return TimerPlan.Outcome.NotificationsOff
            val timer = TimerPlan.newTimer(action.actionId, action.label, action.durationS, now)
            val next = State(state.active + timer, state.seen + TimerPlan.Seen(timer.actionId, now.wallMs))
            if (!write(app, next)) return TimerPlan.Outcome.Failed("storage")
            val exact = try {
                arm(app, timer, now)
            } catch (e: Exception) {
                write(app, before)
                return TimerPlan.Outcome.Failed(e.javaClass.simpleName.ifEmpty { "Exception" })
            }
            val shown = postCountdown(app, timer, now, audio == TimerPlan.Audio.AUDIBLE)
            return TimerPlan.Outcome.Set(timer, exact, audio == TimerPlan.Audio.AUDIBLE, shown)
        }
    }

    /** Cancel before it rings. False if it was not active (already rung or cancelled). The id stays seen. */
    fun cancel(context: Context, actionId: String): Boolean {
        val app = context.applicationContext
        synchronized(lock) {
            val state = read(app)
            val hit = state.active.firstOrNull { it.actionId == actionId } ?: return false
            alarms(app).cancel(firePending(app, actionId))
            write(app, state.copy(active = state.active - hit))
            notifications(app).cancel(actionId, NOTIFICATION_ID)
            return true
        }
    }

    /** The alarm went off. Early (clock jumped forward): re-armed. Otherwise it rings until stopped. */
    fun fired(context: Context, actionId: String, now: TimerPlan.Now = now(context)) {
        val app = context.applicationContext
        synchronized(lock) {
            val state = read(app)
            val hit = state.active.firstOrNull { it.actionId == actionId } ?: return
            if (TimerPlan.firedEarly(hit, now)) {
                try {
                    arm(app, hit, now)
                    return
                } catch (_: Exception) {
                    // Cannot wait any longer: ring now rather than never.
                }
            }
            write(app, state.copy(active = state.active - hit))
            ensureChannels(app)
            notifications(app).notify(actionId, NOTIFICATION_ID, ringing(app, hit, Ring.NOW))
        }
    }

    /**
     * App start, BOOT_COMPLETED, MY_PACKAGE_REPLACED, TIME_SET: re-arm what is ahead at its
     * stored deadline, report what ran out while off, and report -- as a failure, never as
     * "expired" -- a timer the OS would not take back.
     */
    fun recover(context: Context, now: TimerPlan.Now = now(context)) {
        val app = context.applicationContext
        synchronized(lock) {
            val state = read(app)
            val (ahead, expired) = TimerPlan.restore(state.active, now)
            ensureChannels(app)
            val kept = mutableListOf<TimerPlan.Active>()
            for (t in ahead) {
                try {
                    arm(app, t, now)
                    kept += t
                    postCountdown(app, t, now, audio(app) == TimerPlan.Audio.AUDIBLE)
                } catch (_: Exception) {
                    notifications(app).notify(t.actionId, NOTIFICATION_ID, ringing(app, t, Ring.LOST))
                }
            }
            for (t in expired) notifications(app).notify(t.actionId, NOTIFICATION_ID, ringing(app, t, Ring.MISSED))
            write(app, state.copy(active = kept, seen = TimerPlan.prune(state.seen, now.wallMs)))
        }
    }

    /** Stop a ringing notification. */
    fun stop(context: Context, actionId: String) {
        notifications(context.applicationContext).cancel(actionId, NOTIFICATION_ID)
    }

    // --- OS ---------------------------------------------------------------------------

    /** True when the alarm is exact. Throws when the OS refuses: the caller reports it. */
    private fun arm(app: Context, t: TimerPlan.Active, now: TimerPlan.Now): Boolean {
        val am = alarms(app)
        val pi = firePending(app, t.actionId)
        val exactAllowed = Build.VERSION.SDK_INT < Build.VERSION_CODES.S || am.canScheduleExactAlarms()
        return if (exactAllowed) {
            am.setAlarmClock(AlarmManager.AlarmClockInfo(TimerPlan.wallTrigger(t, now), openApp(app)), pi)
            true
        } else {
            val left = TimerPlan.remainingMs(t, now).coerceAtLeast(0)
            am.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, now.elapsedMs + left, pi)
            false
        }
    }

    /** Blocked: nothing can show. Silent: it shows but makes no sound. */
    fun audio(context: Context): TimerPlan.Audio {
        val nm = notifications(context.applicationContext)
        val ring = nm.getNotificationChannel(CHANNEL_RING)
        return TimerPlan.audio(nm.areNotificationsEnabled(), ring?.importance, ring?.sound != null)
    }

    private fun countdownShown(app: Context): Boolean {
        val ch = notifications(app).getNotificationChannel(CHANNEL_COUNTDOWN) ?: return false
        return ch.importance != NotificationManager.IMPORTANCE_NONE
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

    fun title(t: TimerPlan.Active): String =
        "Timer: ${TimerPlan.duration(t.durationS)}" + if (t.label.isEmpty()) "" else " · ${t.label}"

    /** Posts the countdown; false when its channel is off (the in-app list still cancels). */
    private fun postCountdown(app: Context, t: TimerPlan.Active, now: TimerPlan.Now, audible: Boolean): Boolean {
        if (!countdownShown(app)) return false
        val n = Notification.Builder(app, CHANNEL_COUNTDOWN)
            .setSmallIcon(R.drawable.ic_kaliv_clock)
            .setContentTitle(title(t))
            .setContentText(if (audible) "Ringer på denne telefon" else "Vises, men lydløs: kanalen er slået fra")
            .setWhen(TimerPlan.wallTrigger(t, now))
            .setShowWhen(true)
            .setUsesChronometer(true)
            .setChronometerCountDown(true)
            .setOngoing(true)
            .setContentIntent(openApp(app))
            .addAction(Notification.Action.Builder(null, "Annullér", actionPending(app, ACTION_CANCEL, t.actionId)).build())
            .build()
        notifications(app).notify(t.actionId, NOTIFICATION_ID, n)
        return true
    }

    private enum class Ring { NOW, MISSED, LOST }

    private fun ringing(app: Context, t: TimerPlan.Active, kind: Ring): Notification {
        val b = Notification.Builder(app, CHANNEL_RING)
            .setSmallIcon(R.drawable.ic_kaliv_clock)
            .setContentTitle(
                when (kind) {
                    Ring.NOW -> "Tiden er gået"
                    Ring.MISSED -> "Timeren udløb, mens telefonen var slukket"
                    Ring.LOST -> "Timeren kunne ikke genoptages — den ringer ikke"
                },
            )
            .setContentText(title(t))
            .setCategory(Notification.CATEGORY_ALARM)
            .setAutoCancel(true)
            .setContentIntent(openApp(app))
        if (kind == Ring.NOW) {
            b.addAction(Notification.Action.Builder(null, "Stop", actionPending(app, ACTION_STOP, t.actionId)).build())
        }
        val n = b.build()
        // Rings until stopped, like a kitchen timer. A late notice after a reboot does not.
        if (kind == Ring.NOW) n.flags = n.flags or Notification.FLAG_INSISTENT
        return n
    }

    private fun alarms(c: Context) = c.getSystemService(AlarmManager::class.java)
    private fun notifications(c: Context) = c.getSystemService(NotificationManager::class.java)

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

    // --- storage: one value, one commit ------------------------------------------------

    private fun prefs(app: Context) = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun active(context: Context): List<TimerPlan.Active> = synchronized(lock) { read(context.applicationContext).active }

    private fun read(app: Context): State {
        val raw = prefs(app).getString(KEY_STATE, null) ?: return State(emptyList(), emptyList()).also { _active.value = it.active }
        val state = try {
            val o = JSONObject(raw)
            val a = o.optJSONArray("active") ?: JSONArray()
            val s = o.optJSONArray("seen") ?: JSONArray()
            State(
                (0 until a.length()).mapNotNull { i ->
                    val t = a.optJSONObject(i) ?: return@mapNotNull null
                    val id = t.optString("id")
                    val label = t.optString("label")
                    val d = t.optInt("duration_s")
                    if (!ClientActionContract.isActionId(id) || !ClientActionContract.validLabel(label) ||
                        d !in ClientActionContract.MIN_SECONDS..ClientActionContract.MAX_SECONDS
                    ) return@mapNotNull null
                    TimerPlan.Active(id, label, d, t.optLong("fire_at_elapsed_ms"), t.optLong("fire_at_wall_ms"),
                        t.optInt("boot", -1))
                }.distinctBy { it.actionId },
                (0 until s.length()).mapNotNull { i ->
                    val e = s.optJSONObject(i) ?: return@mapNotNull null
                    val id = e.optString("id")
                    if (!ClientActionContract.isActionId(id)) null else TimerPlan.Seen(id, e.optLong("at_wall_ms"))
                },
            )
        } catch (_: Exception) {
            State(emptyList(), emptyList())
        }
        _active.value = state.active
        return state
    }

    private fun write(app: Context, state: State): Boolean {
        val a = JSONArray()
        state.active.forEach {
            a.put(JSONObject().put("id", it.actionId).put("label", it.label).put("duration_s", it.durationS)
                .put("fire_at_elapsed_ms", it.fireAtElapsedMs).put("fire_at_wall_ms", it.fireAtWallMs).put("boot", it.boot))
        }
        val s = JSONArray()
        state.seen.forEach { s.put(JSONObject().put("id", it.actionId).put("at_wall_ms", it.atWallMs)) }
        val ok = prefs(app).edit().putString(KEY_STATE, JSONObject().put("active", a).put("seen", s).toString()).commit()
        if (ok) _active.value = state.active
        return ok
    }
}
