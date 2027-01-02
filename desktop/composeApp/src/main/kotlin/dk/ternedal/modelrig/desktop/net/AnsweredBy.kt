package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.net.URLDecoder

/**
 * U4-P4c: who answered, as the rig says it, in the words the bubble shows; the same as the phone's
 * (logic/AnsweredBy.kt there). Null: the rig named nobody, and nothing is guessed.
 */
internal object AnsweredBy {
    const val ID_HEADER = "X-Kaliv-Person"
    const val NAME_HEADER = "X-Kaliv-Person-Name"

    /** Tools and documents: the `person` of the answer, whatever shape it came in. */
    fun of(person: JsonElement?): String? =
        (person as? JsonObject)?.let { label(text(it["display_name"]), text(it["person_revision"])) }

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
            part.orEmpty().map { if (it.isISOControl()) ' ' else it }.joinToString("").trim()
        }
        return when {
            shown[0].isNotEmpty() -> shown.filter { it.isNotEmpty() }.joinToString(" · ")
            shown[1].isNotEmpty() -> "valgt person · ${shown[1]}"
            else -> null
        }
    }

    private fun text(value: JsonElement?): String? = (value as? JsonPrimitive)?.takeIf { it.isString }?.content
}
