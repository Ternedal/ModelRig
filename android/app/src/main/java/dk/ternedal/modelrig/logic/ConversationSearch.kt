package dk.ternedal.modelrig.logic

/**
 * U5-V6c: how the search in the conversation list compares and shows a message. All of it is on
 * the phone: nothing is asked of the rig or the cloud.
 */
object ConversationSearch {
    private const val BEFORE = 12
    private const val AFTER = 70
    private val SPACES = Regex("\\s+")

    fun words(typed: String): String = typed.trim().replace(SPACES, " ")

    /**
     * The line that shows why [text] matches [words], or null when it does not. The same text is
     * searched and shown: first as the list shows it ([plain]), so a phrase across formatting or a
     * line break is found; then as written, for what the plain form leaves out (a link's address).
     *
     * The match is always whole in the line, however long, with a little before and after it.
     */
    fun line(text: String, words: String, plain: (String) -> String): String? {
        if (words.isEmpty() || !possible(text, words)) return null
        val shown = listOf(plain(text), text.replace(SPACES, " ")).firstOrNull { it.contains(words, ignoreCase = true) } ?: return null
        val at = shown.indexOf(words, ignoreCase = true)
        // From a word's start, never from the middle of one.
        val from = if (at <= BEFORE) 0 else shown.indexOf(' ', at - BEFORE).let { if (it in 0 until at) it + 1 else at }
        var to = minOf(shown.length, at + words.length + AFTER)
        while (to < shown.length && Character.isLowSurrogate(shown[to])) to++
        return (if (from > 0) "… " else "") + shown.substring(from, to) + (if (to < shown.length) " …" else "")
    }

    /**
     * A cheap no, so that the formatting is not worked through for every message: apart from link
     * addresses and a code fence's language, the plain form leaves out signs and spaces only.
     */
    private fun possible(text: String, words: String): Boolean =
        "](" in text || "```" in text || letters(text).contains(letters(words), ignoreCase = true)

    private fun letters(s: String) = s.filter(Char::isLetterOrDigit)
}
