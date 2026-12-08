package dk.ternedal.modelrig.net

import org.json.JSONArray

/**
 * #2166 (option A): an action the rig asks THIS device to carry out, after the human
 * approved it on the card. Today only a countdown timer: the rig schedules nothing,
 * the phone's own alarm rings.
 *
 * Wire contract `kaliv-client-action/timer/v1` (worker/app/timer_tool.py):
 * `{schema, kind:"timer", action_id:32 lowercase hex, duration_s:1..86400, label:<=60}`.
 */
data class TimerAction(val actionId: String, val durationS: Int, val label: String)

object ClientActionContract {
    const val TIMER_SCHEMA = "kaliv-client-action/timer/v1"
    const val MIN_SECONDS = 1
    const val MAX_SECONDS = 86_400
    const val MAX_LABEL = 60
    const val MAX_ACTIONS = 8
    private val ACTION_ID = Regex("[0-9a-f]{32}")
    private val KEYS = setOf("schema", "kind", "action_id", "duration_s", "label")

    fun isActionId(s: String): Boolean = ACTION_ID.matches(s)

    private val BAD_TYPES = setOf(
        Character.CONTROL.toInt(), Character.FORMAT.toInt(), Character.LINE_SEPARATOR.toInt(),
        Character.PARAGRAPH_SEPARATOR.toInt(), Character.SURROGATE.toInt(), Character.PRIVATE_USE.toInt(),
        Character.UNASSIGNED.toInt(),
    )

    /** Same rule as the rig (#2535 review): no control, bidi/zero-width format, separator, private or unassigned. */
    fun validLabel(s: String): Boolean =
        s.length <= MAX_LABEL && s == s.trim() && s.codePoints().allMatch { Character.getType(it) !in BAD_TYPES }

    /**
     * Only an exact, valid action counts: an unknown field, a fractional or string
     * duration, an out-of-range value or a malformed id drops that entry -- never
     * guessed at. Absent on older rigs -> empty. Duplicate ids keep the first.
     */
    fun parse(a: JSONArray?): List<TimerAction> {
        if (a == null) return emptyList()
        return (0 until minOf(a.length(), MAX_ACTIONS)).mapNotNull { i ->
            val o = a.optJSONObject(i) ?: return@mapNotNull null
            val keys = o.keys().asSequence().toSet()
            if (keys != KEYS) return@mapNotNull null
            if (o.opt("schema") != TIMER_SCHEMA || o.opt("kind") != "timer") return@mapNotNull null
            val id = o.opt("action_id") as? String ?: return@mapNotNull null
            if (!isActionId(id)) return@mapNotNull null
            val d = o.opt("duration_s")
            val seconds = when (d) {
                is Int -> d
                is Long -> if (d in MIN_SECONDS..MAX_SECONDS) d.toInt() else return@mapNotNull null
                else -> return@mapNotNull null
            }
            if (seconds !in MIN_SECONDS..MAX_SECONDS) return@mapNotNull null
            val label = o.opt("label") as? String ?: return@mapNotNull null
            if (!validLabel(label)) return@mapNotNull null
            TimerAction(id, seconds, label)
        }.distinctBy { it.actionId }
    }
}
