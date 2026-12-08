package dk.ternedal.modelrig.logic

/**
 * #2166 (option A): the decisions behind a timer on this phone, without Android.
 *
 * The honesty rule: the app says "sat" only after the OS accepted the alarm, and it
 * says plainly when the timer will show but not sound. Every other outcome says that
 * no timer was set, and why.
 *
 * Time: the deadline is MONOTONIC. While the phone stays on, a timer is
 * `fireAtElapsedMs` on SystemClock.elapsedRealtime(), so a clock correction or a
 * manual time change never stretches or shortens it. elapsedRealtime restarts at a
 * reboot, so each timer also records the boot it was set in; after a reboot the
 * only surviving reference is the wall clock (`fireAtWallMs`), and that is the
 * documented recovery policy.
 */
object TimerPlan {
    /** A point in time as the phone sees it: wall clock, monotonic clock, and which boot. */
    data class Now(val wallMs: Long, val elapsedMs: Long, val boot: Int)

    /** One timer this phone has accepted. */
    data class Active(
        val actionId: String,
        val label: String,
        val durationS: Int,
        val fireAtElapsedMs: Long,
        val fireAtWallMs: Long,
        val boot: Int,
    )

    /**
     * An action id already acted on, and when -- on the MONOTONIC clock of the boot it was
     * seen in. The replay guard never reads the wall clock (#2536 review): a clock set
     * forward cannot age an id out.
     */
    data class Seen(val actionId: String, val atElapsedMs: Long, val boot: Int)

    enum class Audio { AUDIBLE, SILENT, BLOCKED }

    /** NotificationManager importance values (stable platform constants). */
    const val IMPORTANCE_NONE = 0
    const val IMPORTANCE_DEFAULT = 3

    /**
     * Whether a timer can show and sound. [ringImportance] null = the ring channel is missing.
     * A channel below DEFAULT importance, or without a sound, shows but makes no sound.
     */
    fun audio(notificationsEnabled: Boolean, ringImportance: Int?, ringHasSound: Boolean): Audio = when {
        !notificationsEnabled || ringImportance == null || ringImportance == IMPORTANCE_NONE -> Audio.BLOCKED
        ringImportance < IMPORTANCE_DEFAULT || !ringHasSound -> Audio.SILENT
        else -> Audio.AUDIBLE
    }

    sealed interface Outcome {
        /**
         * The OS accepted the alarm. [exact] false: Android may deliver it a little late.
         * [audible] false: it will show, but the ring channel makes no sound.
         * [countdownShown] false: no countdown notification; cancel it in the app.
         */
        data class Set(val timer: Active, val exact: Boolean, val audible: Boolean, val countdownShown: Boolean) : Outcome
        /** The same action_id was already acted on: nothing new is set. */
        data object Duplicate : Outcome
        /** Notifications are blocked: nothing could show or ring. */
        data object NotificationsOff : Outcome
        /** The OS refused, storage failed, or a cap was hit: no timer. A code, never a message. */
        data class Failed(val reason: String) : Outcome
    }

    const val MAX_ACTIVE = 20
    const val MAX_SEEN = 500
    /**
     * How long an acted-on id is remembered. A confirm answer is delivered once per
     * approval and the rig refuses a replayed confirm; this guards a replayed answer
     * inside the app, and covers the longest timer (24 h) twice over.
     */
    const val SEEN_HORIZON_MS = 48L * 60 * 60 * 1000

    /** Already active or already acted on: checked against the full stored list, BEFORE [prune]. */
    fun isDuplicate(actionId: String, seen: List<Seen>, active: List<Active>): Boolean =
        active.any { it.actionId == actionId } || seen.any { it.actionId == actionId }

    /** Whether to act on [actionId] at all: never if it is active or was seen, never past the caps. */
    fun admit(actionId: String, seen: List<Seen>, active: List<Active>): Outcome? = when {
        active.any { it.actionId == actionId } || seen.any { it.actionId == actionId } -> Outcome.Duplicate
        active.size >= MAX_ACTIVE -> Outcome.Failed("too_many_timers")
        seen.size >= MAX_SEEN -> Outcome.Failed("too_many_recent")
        else -> null
    }

    /**
     * The replay guard after aging, without the wall clock:
     * - seen in THIS boot: kept until [SEEN_HORIZON_MS] of monotonic time has passed;
     * - seen in an earlier boot (its monotonic clock is gone): kept by count only, the
     *   oldest dropped first, and only to make room -- an id from before a reboot is
     *   never aged out by a clock.
     * Earlier-boot ids leave one slot free, so only current-boot ids inside the horizon can
     * fill the guard -- and those are never dropped (admit() refuses with too_many_recent).
     */
    fun prune(seen: List<Seen>, now: Now): List<Seen> {
        val current = seen.filter { now.boot >= 0 && it.boot == now.boot }
            .filter { now.elapsedMs - it.atElapsedMs < SEEN_HORIZON_MS }
        val earlier = seen.filter { !(now.boot >= 0 && it.boot == now.boot) }
        // One slot is always left for the next id: old ids make room, they never block.
        val room = (MAX_SEEN - 1 - current.size).coerceAtLeast(0)
        return earlier.takeLast(room) + current
    }

    fun seen(actionId: String, now: Now): Seen = Seen(actionId, now.elapsedMs, now.boot)

    fun newTimer(actionId: String, label: String, durationS: Int, now: Now): Active =
        Active(actionId, label, durationS, now.elapsedMs + durationS * 1000L, now.wallMs + durationS * 1000L, now.boot)

    /** Milliseconds left: monotonic within the boot it was set in, wall clock after a reboot. */
    fun remainingMs(t: Active, now: Now): Long =
        if (t.boot == now.boot && now.boot >= 0) t.fireAtElapsedMs - now.elapsedMs else t.fireAtWallMs - now.wallMs

    /** The wall-clock moment to hand to AlarmManager.setAlarmClock for the monotonic deadline. */
    fun wallTrigger(t: Active, now: Now): Long = now.wallMs + remainingMs(t, now).coerceAtLeast(0)

    /** An alarm that fires more than this early (the wall clock jumped forward) is re-armed, not rung. */
    const val EARLY_TOLERANCE_MS = 1_000L

    fun firedEarly(t: Active, now: Now): Boolean = remainingMs(t, now) > EARLY_TOLERANCE_MS

    /**
     * After a reboot, an app update, a clock change or an app start: what to re-arm (moved
     * onto this boot's monotonic clock) and what already ran out.
     */
    fun restore(active: List<Active>, now: Now): Pair<List<Active>, List<Active>> {
        val (ahead, expired) = active.partition { remainingMs(it, now) > 0 }
        val rebased = ahead.map { t ->
            val left = remainingMs(t, now)
            t.copy(fireAtElapsedMs = now.elapsedMs + left, fireAtWallMs = now.wallMs + left, boot = now.boot)
        }
        return rebased to expired
    }

    fun duration(seconds: Int): String {
        val h = seconds / 3600
        val m = (seconds % 3600) / 60
        val s = seconds % 60
        val parts = buildList {
            if (h > 0) add(if (h == 1) "1 time" else "$h timer")
            if (m > 0) add(if (m == 1) "1 minut" else "$m minutter")
            if (s > 0) add(if (s == 1) "1 sekund" else "$s sekunder")
        }
        return parts.joinToString(" ").ifEmpty { "0 sekunder" }
    }

    /** "4:59" / "1:02:03" left; never negative. */
    fun clock(ms: Long): String {
        val total = (ms.coerceAtLeast(0) + 999) / 1000
        val h = total / 3600
        val m = (total % 3600) / 60
        val sec = total % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, sec) else "%d:%02d".format(m, sec)
    }

    private fun named(label: String) = if (label.isEmpty()) "" else " («$label»)"

    /** The line the chat shows (and saves) for an outcome. */
    fun text(outcome: Outcome, durationS: Int, label: String): String = when (outcome) {
        is Outcome.Set -> buildString {
            append("⏱ Timer sat på denne telefon: ${duration(durationS)}${named(label)}.")
            if (!outcome.audible) {
                append(" Den vises, men laver ingen lyd: kanalen «Timere der ringer» er sat til lydløs.")
            }
            if (!outcome.exact) append(" Android tillader ikke præcise alarmer lige nu, så den kan ringe lidt for sent.")
            if (!outcome.countdownShown) append(" Nedtællingen vises ikke som notifikation; annullér den i Kaliv.")
        }
        Outcome.Duplicate ->
            "⏱ Den godkendelse er allerede behandlet på denne telefon — der blev ikke sat en ny timer. " +
                "Se de kørende timere i Kaliv."
        Outcome.NotificationsOff ->
            "⏱ Timeren blev IKKE sat: notifikationer er slået fra for Kaliv, så den ville hverken kunne vises eller ringe. " +
                "Slå dem til og bed om timeren igen."
        is Outcome.Failed -> when (outcome.reason) {
            "too_many_timers" -> "⏱ Timeren blev IKKE sat: der kører allerede $MAX_ACTIVE timere."
            "too_many_recent" -> "⏱ Timeren blev IKKE sat: der er sat for mange timere de seneste 48 timer."
            "storage" -> "⏱ Timeren blev IKKE sat: den kunne ikke gemmes på telefonen."
            else -> "⏱ Timeren blev IKKE sat: telefonen afviste alarmen (${outcome.reason})."
        }
    }
}
