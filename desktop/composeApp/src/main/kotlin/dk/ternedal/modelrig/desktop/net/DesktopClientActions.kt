package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull

/** #2166 (option A): a countdown timer the human approved for THIS pc to ring. */
data class DesktopTimerAction(val actionId: String, val durationS: Int, val label: String)

/**
 * `client_actions` on a confirm answer, contract `kaliv-client-action/timer/v1`
 * (worker/app/timer_tool.py), read exactly like the Android client: anything off
 * the contract is dropped, never guessed at, and never costs the answer.
 */
object DesktopClientActions {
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

    private fun str(o: JsonObject, key: String): String? =
        (o[key] as? JsonPrimitive)?.takeIf { it.isString }?.content

    fun parse(raw: JsonElement?): List<DesktopTimerAction> {
        val array = raw as? JsonArray ?: return emptyList()
        return array.take(MAX_ACTIONS).mapNotNull { item ->
            val o = item as? JsonObject ?: return@mapNotNull null
            if (o.keys != KEYS) return@mapNotNull null
            if (str(o, "schema") != TIMER_SCHEMA || str(o, "kind") != "timer") return@mapNotNull null
            val id = str(o, "action_id") ?: return@mapNotNull null
            if (!isActionId(id)) return@mapNotNull null
            val d = (o["duration_s"] as? JsonPrimitive)?.takeIf { !it.isString } ?: return@mapNotNull null
            // A JSON integer only: "300.0", "3e2" and true have no longOrNull.
            val seconds = d.longOrNull ?: return@mapNotNull null
            if (d.content != seconds.toString()) return@mapNotNull null
            if (seconds !in MIN_SECONDS.toLong()..MAX_SECONDS.toLong()) return@mapNotNull null
            val label = str(o, "label") ?: return@mapNotNull null
            if (!validLabel(label)) return@mapNotNull null
            DesktopTimerAction(id, seconds.toInt(), label)
        }.distinctBy { it.actionId }
    }
}
