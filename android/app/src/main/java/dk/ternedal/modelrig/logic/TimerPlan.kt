package dk.ternedal.modelrig.logic

/**
 * #2166 (option A): the decisions behind a timer on this phone, without Android.
 *
 * The honesty rule: the app says "sat" only after the OS accepted the alarm. Every
 * other outcome says plainly that no timer rings, and why.
 */
object TimerPlan {
    /** One timer this phone has accepted. [fireAtMs] is wall-clock (System.currentTimeMillis). */
    data class Active(val actionId: String, val label: String, val durationS: Int, val fireAtMs: Long)

    sealed interface Outcome {
        /** The OS accepted the alarm. [exact] false: Android may deliver it a little late. */
        data class Set(val timer: Active, val exact: Boolean) : Outcome
        /** The same action_id was already acted on: nothing new is set. */
        data object Duplicate : Outcome
        /** Notifications are off: the alarm could fire, but nothing would ring or show. */
        data object NotificationsOff : Outcome
        /** The OS refused or threw: no timer. Carries a type name, never a message. */
        data class Failed(val reason: String) : Outcome
    }

    const val MAX_ACTIVE = 20
    const val MAX_SEEN = 200

    /** Whether to act on [actionId] at all: never twice, never past the cap. */
    fun admit(actionId: String, seen: Collection<String>, activeCount: Int): Outcome? = when {
        actionId in seen -> Outcome.Duplicate
        activeCount >= MAX_ACTIVE -> Outcome.Failed("too_many_timers")
        else -> null
    }

    fun fireAt(nowMs: Long, durationS: Int): Long = nowMs + durationS * 1000L

    /** The seen-list after acting on [actionId], newest last, bounded. */
    fun remember(seen: List<String>, actionId: String): List<String> =
        (seen.filter { it != actionId } + actionId).takeLast(MAX_SEEN)

    /** After a reboot or an app update: what to re-arm, and what already expired while off. */
    fun restore(active: List<Active>, nowMs: Long): Pair<List<Active>, List<Active>> =
        active.partition { it.fireAtMs > nowMs }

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

    private fun named(label: String) = if (label.isEmpty()) "" else " («$label»)"

    /** The line the chat shows (and saves) for an outcome. */
    fun text(outcome: Outcome, durationS: Int, label: String): String = when (outcome) {
        is Outcome.Set ->
            "⏱ Timer sat på denne telefon: ${duration(durationS)}${named(label)}." +
                if (outcome.exact) "" else " Android tillader ikke præcise alarmer lige nu, så den kan ringe lidt for sent."
        Outcome.Duplicate -> "⏱ Den timer er allerede sat på denne telefon — der blev ikke sat en til."
        Outcome.NotificationsOff ->
            "⏱ Timeren blev IKKE sat: notifikationer er slået fra for Kaliv, så den ville ikke kunne ringe. " +
                "Slå dem til og bed om timeren igen."
        is Outcome.Failed ->
            if (outcome.reason == "too_many_timers") "⏱ Timeren blev IKKE sat: der kører allerede $MAX_ACTIVE timere."
            else "⏱ Timeren blev IKKE sat: telefonen afviste alarmen (${outcome.reason})."
    }
}
