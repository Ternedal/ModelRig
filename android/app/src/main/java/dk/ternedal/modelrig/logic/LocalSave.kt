package dk.ternedal.modelrig.logic

/**
 * Android's counterpart to the desktop's `saveReply`/`requireSaved` (#2663 P2.2, #2679): a reply
 * this phone could not store is still the turn's answer. It stays on screen with a line that says
 * so; the failure neither passes in silence nor ends the turn (O5 still writes a cloud answer to
 * the rig, and the chat is free for the next message).
 */
object LocalSave {
    const val READ_ONLY = "samtalen er slettet eller skrivebeskyttet på telefonen"
    const val NOT_WRITTEN = "beskeden kunne ikke skrives i databasen"

    /**
     * Runs [save]; null when it stored what it should, otherwise why not. [takesMessages]:
     * whether the conversation can be written to now. If it can, or if that cannot be read, the
     * write itself failed; the conversation is never blamed by default. Not suspending, so no
     * cancellation can be swallowed here.
     */
    fun attempt(takesMessages: () -> Boolean, save: () -> Boolean): String? {
        val stored = try { save() } catch (_: Exception) { return NOT_WRITTEN }
        if (stored) return null
        val writable = try { takesMessages() } catch (_: Exception) { true }
        return if (writable) NOT_WRITTEN else READ_ONLY
    }

    /** The bubble's line for a failed save, after any line it already has ("[afbrudt]"). */
    fun note(current: String?, why: String): String =
        listOfNotNull(current, "_[ikke gemt på telefonen: $why]_").joinToString("\n\n")

    /**
     * Puts the line on [message] if that very message is still in [messages]. A switch away and
     * back replaces the list with the saved rows, and then nothing is marked.
     */
    fun <T : Any> mark(messages: MutableList<T>, message: T?, withLine: (T) -> T) {
        if (message == null) return
        val at = messages.indexOfFirst { it === message }
        if (at >= 0) messages[at] = withLine(message)
    }
}
