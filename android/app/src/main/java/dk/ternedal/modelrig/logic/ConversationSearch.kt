package dk.ternedal.modelrig.logic

/**
 * U5-V6c: how the search in the conversation list compares and shows a message. All of it is on
 * the phone: nothing is asked of the rig or the cloud.
 */
object ConversationSearch {
    private const val BEFORE = 12
    private const val AFTER = 70
    private val SPACES = Regex("[\\s\\p{Z}]+")

    /** Every run of spaces, tabs and line breaks is one space, in what is typed and in what is searched. */
    fun words(text: String): String = text.replace(SPACES, " ").trim()

    fun inTitle(title: String, words: String): Boolean = words(title).contains(words, ignoreCase = true)

    /**
     * The line that shows why [text] matches [words], or null when it does not. The same text is
     * searched and shown: first as the list shows it ([plain]), so a phrase across formatting or a
     * line break is found; then as written, for what the plain form leaves out (a link's address).
     *
     * The match is always whole in the line, however long, with a little before and after it.
     */
    fun line(text: String, words: String, plain: (String) -> String): String? {
        if (words.isEmpty() || !possible(text, words)) return null
        val shown = sequenceOf(plain(text), text).map(::words).firstOrNull { it.contains(words, ignoreCase = true) } ?: return null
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
     * It may say yes for nothing, but never no to a match, so letters are brought to one case
     * first, the way ignoreCase compares them, and only then told from signs: U+0345, no letter, is
     * the same as an iota there.
     */
    private fun possible(text: String, words: String): Boolean =
        "](" in text || "```" in text || letters(text).contains(letters(words))

    private fun letters(s: String) = buildString(s.length) {
        for (c in s) {
            val one = Character.toLowerCase(Character.toUpperCase(c))
            if (Character.isLetterOrDigit(one)) append(one)
        }
    }
}
