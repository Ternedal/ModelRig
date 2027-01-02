package dk.ternedal.modelrig.logic

import org.json.JSONObject
import java.net.URLDecoder

/**
 * U4-P4b: who answered, as the rig says it, in the words the bubble shows. Every way of asking the
 * rig comes here, so the same person is named alike whether one wrote, spoke or asked the documents.
 * Null: the rig named nobody, and nothing is guessed.
 */
internal object AnsweredBy {
    const val ID_HEADER = "X-Kaliv-Person"
    const val NAME_HEADER = "X-Kaliv-Person-Name"

    /** Tools, speech and documents: the `person` of the answer. */
    fun of(person: JSONObject?): String? =
        person?.let { label(text(it, "display_name"), text(it, "person_revision")) }

    /**
     * As above, for an answer that says where it came from. The cloud knows no persons, and a rig
     * from before U4-P4a names the chosen one on the cloud's answers too.
     */
    fun ofTools(person: JSONObject?, origin: String?): String? = if (origin == "local") of(person) else null

    /** Plain chat: `<person_id>/<person_revision>`, and the name percent-encoded beside it. */
    fun of(id: String?, encodedName: String?): String? {
        // "unavailable" and "not-local" are not somebody: the app's own text answered.
        val revision = id?.substringAfter('/', "").orEmpty()
        if (revision.isEmpty()) return null
        // A "+" is a plus here; the decoder is made for forms, where it is a space.
        val name = encodedName?.let { runCatching { URLDecoder.decode(it.replace("+", "%2B"), "UTF-8") }.getOrNull() }
        return label(name, revision)
    }

    fun label(name: String?, revision: String?): String? {
        val shown = listOf(name, revision).map { part ->
            part.orEmpty().map { if (it.isISOControl() || it == '\u2028' || it == '\u2029') ' ' else it }.joinToString("").trim()
        }
        return when {
            shown[0].isNotEmpty() -> shown.filter { it.isNotEmpty() }.joinToString(" · ")
            shown[1].isNotEmpty() -> "valgt person · ${shown[1]}"
            else -> null
        }
    }

    // Only text is a name: optString would make one of a null or a number.
    private fun text(o: JSONObject, key: String): String? = o.opt(key) as? String
}
