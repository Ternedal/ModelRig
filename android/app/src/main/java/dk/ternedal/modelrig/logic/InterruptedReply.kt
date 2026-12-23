package dk.ternedal.modelrig.logic

/**
 * P2.2 of the review of #2668, on Android: what Kaliv said, apart from this phone's line about
 * it. A reply that was stopped or cut off is shown with [NOTE] under it, but the line is never
 * history: the model would read it as its own words. A row is split by how it was saved
 * (`message.provisional`), never by what it says.
 */
object InterruptedReply {
    const val NOTE = "_[afbrudt]_"

    /** Saved before this split: [NOTE] is the last paragraph of the text. */
    const val WITH_LINE = 1

    /** The text is only what arrived. */
    const val TEXT_ONLY = 2

    /** The text with its line under it, as it is shown, shared and exported. */
    fun shown(text: String, note: String?): String = if (note == null) text else "$text\n\n$note"

    /** A saved row's own text and, for an interrupted reply, the line under it. */
    fun split(role: String, content: String, provisional: Int): Pair<String, String?> = when {
        role != "assistant" -> content to null
        provisional == TEXT_ONLY -> content to NOTE
        provisional == WITH_LINE -> content.removeSuffix("\n\n$NOTE") to NOTE
        else -> content to null
    }
}
