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

    /**
     * What a turn's ending makes of [raw]. A cut-off reply is kept only when it says something
     * once cleaned (P2.1 on #2680): spaces or an emoji alone are no answer. Such a turn failed, as
     * one that gave nothing: an error with a retry, neither saved nor history.
     */
    data class Ending(val text: String, val interrupted: Boolean, val failed: Boolean)

    fun ending(raw: String, failure: Boolean, clean: (String) -> String): Ending {
        val text = clean(raw)
        val kept = failure && text.isNotBlank()
        return Ending(if (failure && !kept) "" else text, interrupted = kept, failed = failure && !kept)
    }

    /** Stop was pressed before Kaliv said anything. */
    const val STOPPED = "Stoppet, før der kom et svar."

    /**
     * What a turn that gave no words says. A stop cancels the call, and that comes back as a lost
     * connection ([java.io.IOException]): the user did it, so neither the rig nor the net is blamed.
     * An answer that was a refusal is still shown as one, also when Stop was pressed.
     */
    fun failedText(stopped: Boolean, err: Throwable, otherwise: (Throwable) -> String): String =
        if (stopped && err is java.io.IOException) STOPPED else otherwise(err)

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
