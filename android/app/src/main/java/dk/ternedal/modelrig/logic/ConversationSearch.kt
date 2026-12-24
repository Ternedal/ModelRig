package dk.ternedal.modelrig.logic

/**
 * U5-V6c: the search in the conversation list reads the messages too, not the titles alone.
 * All of it is on the phone: nothing is asked of the rig or the cloud.
 */
object ConversationSearch {
    const val SEARCHING = "Søger …"
    const val TITLES_ONLY = "Beskederne kunne ikke gennemsøges. Kun titler vises."
    private const val BEFORE = 24
    private const val LENGTH = 90

    /** What a finished search found: conversation id to the line that matched. */
    data class Found(val query: String, val lines: Map<Long, String>, val failed: Boolean = false)

    fun query(typed: String): String = typed.trim()

    /** The words around the first match, so that the reason for the hit is seen in one line. */
    fun line(text: String, query: String, plain: (String) -> String): String {
        val cleaned = plain(text)
        // The match may be in what the plain form leaves out (a link's address): then the raw text.
        val shown = if (cleaned.contains(query, ignoreCase = true)) cleaned else text.replace(Regex("\\s+"), " ")
        val at = shown.indexOf(query, ignoreCase = true).coerceAtLeast(0)
        if (at <= BEFORE) return shown.take(LENGTH)
        // From a word's start, never from the middle of one (or of a surrogate pair).
        val from = shown.indexOf(' ', at - BEFORE).let { if (it in 0 until at) it + 1 else at }
        return "… " + shown.substring(from).take(LENGTH)
    }

    /** Null: the messages for [typed] are not searched yet. */
    fun lines(found: Found?, typed: String): Map<Long, String>? = found?.takeIf { it.query == query(typed) }?.lines
}
