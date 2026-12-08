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
 * State is ONE value -- the active timers and the acted-on ids together -- written
 * by [TimerFileStore] as a single fsync'd atomic rename, and always read back from
 * disk, so a crash or a failed write can never leave one updated without the other
 * or memory disagreeing with the disk. Every transition (set, cancel, fire, recover)
 * reads, decides, talks to the OS and writes under one lock: a cancel can never
 * race a restore into re-arming a cancelled timer.
 *
 * Every write's result is checked (#2536 review). Order for [set]: admit (not active,
 * not seen, under the caps) -> notifications can show -> the OS accepts the alarm ->
 * commit {active + timer, seen + id} -> "sat". If the commit fails the alarm is
 * cancelled again and the outcome is "IKKE sat": there is no rollback write that could
 * itself fail. A crash after the alarm but before the commit leaves an alarm with no
 * state; when it fires, [fired] finds nothing and nothing rings -- and "sat" was never
 * said. A crash after the commit is the normal case: [recover] arms it at its stored
 * deadline, never a reset.
 *
 * [cancel] commits the removal FIRST and only then cancels the alarm; if the commit
 * fails it returns false and the timer stays armed, so a restart can never resurrect
 * a timer the app reported as cancelled.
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
    private val lock = Any()

    /** Where the one state value lives. Replaced in tests to force a failed commit. */
    interface Store {
        fun read(app: Context): String?
        fun write(app: Context, value: String): Boolean
    }

    /** The one state value, on disk with transaction semantics ([TimerFileStore]). */
    internal var store: Store = TimerFileStore()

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
            val read = read(app)
            // Duplicate check against EVERYTHING stored, before any aging or eviction
            // (#2536 review): pruning must never forget the very id being checked.
            if (TimerPlan.isDuplicate(action.actionId, read.seen, read.active)) return TimerPlan.Outcome.Duplicate
            val state = read.copy(seen = TimerPlan.prune(read.seen, now))
            TimerPlan.admit(action.actionId, state.seen, state.active)?.let { return it }
            ensureChannels(app)
            val audio = audio(app)
            if (audio == TimerPlan.Audio.BLOCKED) return TimerPlan.Outcome.NotificationsOff
            val timer = TimerPlan.newTimer(action.actionId, action.label, action.durationS, now)
            val exact = try {
                arm(app, timer, now)
            } catch (e: Exception) {
                return TimerPlan.Outcome.Failed(e.javaClass.simpleName.ifEmpty { "Exception" })
            }
            if (!write(app, State(state.active + timer, state.seen + TimerPlan.seen(timer.actionId, now)))) {
                alarms(app).cancel(firePending(app, timer.actionId))
                return TimerPlan.Outcome.Failed("storage")
            }
            val shown = postCountdown(app, timer, now, audio == TimerPlan.Audio.AUDIBLE)
            return TimerPlan.Outcome.Set(timer, exact, audio == TimerPlan.Audio.AUDIBLE, shown)
        }
    }

    /**
     * Cancel before it rings. True only when the removal is saved and the alarm cancelled;
     * false if it was not active, or if the removal could not be saved -- then it stays armed
     * and listed, and nothing about it changed.
     */
    fun cancel(context: Context, actionId: String): Boolean {
        val app = context.applicationContext
        synchronized(lock) {
            val state = read(app)
            val hit = state.active.firstOrNull { it.actionId == actionId } ?: return false
            if (!write(app, state.copy(active = state.active - hit))) return false
            alarms(app).cancel(firePending(app, actionId))
            notifications(app).cancel(actionId, NOTIFICATION_ID)
            return true
        }
    }

    /**
     * The alarm went off. Early (the wall clock jumped forward): re-armed; if that fails the
     * timer is reported as not kept -- it never rings early. On time: it rings until stopped,
     * whether or not its removal could be saved (a later recover then shows it as expired).
     */
    fun fired(context: Context, actionId: String, now: TimerPlan.Now = now(context)) {
        val app = context.applicationContext
        synchronized(lock) {
            val state = read(app)
            val hit = state.active.firstOrNull { it.actionId == actionId } ?: return
            ensureChannels(app)
            if (TimerPlan.firedEarly(hit, now)) {
                val rearmed = try {
                    arm(app, hit, now)
                    true
                } catch (_: Exception) {
                    false
                }
                if (rearmed) return
                // Re-arm refused. Saved removal: it is gone, say so. Removal not saved either:
                // it stays on disk and the next recover (app start, boot, clock change) tries
                // again -- the notice says exactly that, and a successful recover replaces it
                // with the countdown (same tag). Never silent, never an early ring.
                val removed = write(app, state.copy(active = state.active - hit))
                notifications(app).notify(actionId, NOTIFICATION_ID,
                    ringing(app, hit, if (removed) Ring.LOST else Ring.RETRY))
                return
            }
            write(app, state.copy(active = state.active - hit))
            notifications(app).notify(actionId, NOTIFICATION_ID, ringing(app, hit, Ring.NOW))
        }
    }

    /**
     * App start, BOOT_COMPLETED, MY_PACKAGE_REPLACED, TIME_SET: re-arm what is ahead at its
     * stored deadline, report what ran out while off, and report -- as a failure, never as
     * "expired" -- a timer the OS would not take back. Idempotent: if the final commit fails,
     * nothing was lost and the next recover does the same again. Returns whether it was saved.
     */
    fun recover(context: Context, now: TimerPlan.Now = now(context)): Boolean {
        val app = context.applicationContext
        synchronized(lock) {
            val state = read(app)
            val (ahead, expired) = TimerPlan.restore(state.active, now)
            ensureChannels(app)
            val kept = mutableListOf<TimerPlan.Active>()
            val lost = mutableListOf<TimerPlan.Active>()
            for (t in ahead) {
                try {
                    arm(app, t, now)
                    kept += t
                } catch (_: Exception) {
                    lost += t
                }
            }
            if (!write(app, state.copy(active = kept, seen = TimerPlan.prune(state.seen, now)))) return false
            val audible = audio(app) == TimerPlan.Audio.AUDIBLE
            kept.forEach { postCountdown(app, it, now, audible) }
            lost.forEach { notifications(app).notify(it.actionId, NOTIFICATION_ID, ringing(app, it, Ring.LOST)) }
            expired.forEach { notifications(app).notify(it.actionId, NOTIFICATION_ID, ringing(app, it, Ring.MISSED)) }
            return true
        }
    }

    /** Stop a ringing notification. */
    fun stop(context: Context, actionId: String) {
        notifications(context.applicationContext).cancel(actionId, NOTIFICATION_ID)
    }

    // --- OS ---------------------------------------------------------------------------

    /** Tests only: makes [arm] throw as an OS refusal would. */
    internal var armFailureForTest = false

    /** True when the alarm is exact. Throws when the OS refuses: the caller reports it. */
    private fun arm(app: Context, t: TimerPlan.Active, now: TimerPlan.Now): Boolean {
        if (armFailureForTest) throw SecurityException("arm refused (test)")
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

    private enum class Ring { NOW, MISSED, LOST, RETRY }

    private fun ringing(app: Context, t: TimerPlan.Active, kind: Ring): Notification {
        val b = Notification.Builder(app, CHANNEL_RING)
            .setSmallIcon(R.drawable.ic_kaliv_clock)
            .setContentTitle(
                when (kind) {
                    Ring.NOW -> "Tiden er gået"
                    Ring.MISSED -> "Timeren udløb, mens telefonen var slukket"
                    Ring.LOST -> "Timeren kunne ikke genoptages — den ringer ikke"
                    Ring.RETRY -> "Timeren kunne ikke genindstilles — åbn Kaliv for at prøve igen"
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

    fun active(context: Context): List<TimerPlan.Active> = synchronized(lock) { read(context.applicationContext).active }

    private fun read(app: Context): State {
        val raw = store.read(app) ?: return State(emptyList(), emptyList()).also { _active.value = it.active }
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
                    if (!ClientActionContract.isActionId(id)) null
                    else TimerPlan.Seen(id, e.optLong("at_elapsed_ms"), e.optInt("boot", -1))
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
        state.seen.forEach {
            s.put(JSONObject().put("id", it.actionId).put("at_elapsed_ms", it.atElapsedMs).put("boot", it.boot))
        }
        val ok = try {
            store.write(app, JSONObject().put("active", a).put("seen", s).toString())
        } catch (_: Exception) {
            false
        }
        if (ok) _active.value = state.active
        return ok
    }
}
