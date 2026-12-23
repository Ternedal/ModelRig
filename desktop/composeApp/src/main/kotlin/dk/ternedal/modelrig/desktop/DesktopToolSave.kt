package dk.ternedal.modelrig.desktop

/**
 * U1-S3f-2 (as Android's RecordedToolSave, #2649 P2.2): what a finished tool turn saves.
 * For a recorded turn the rig records the answer and its media, not this device's line for a
 * refused later model call (#2585): the row under the reply id holds the rig's answer (null
 * when the answer is blank: the rig records no blank answer, so nothing takes its id) and the
 * line is a local note beside it. An unrecorded turn saves the shown words, without an id, as
 * before. Parked media are already a local note without an id on the desktop.
 */
internal object DesktopToolSave {
    data class Plan(val replyText: String?, val replyId: String?, val note: String?)

    fun plan(shown: String, recorded: Boolean, answer: String, followUp: String?, replyId: String): Plan = when {
        !recorded -> Plan(shown, null, null)
        answer.isBlank() -> Plan(shown, null, null)
        else -> Plan(answer, replyId, followUp)
    }
}

/**
 * #2663 rev. 1 (P2.2): a save that wrote nothing is a failure, not a silent success.
 * `addReplyAndNote` answers false when the conversation is gone or read-only on this pc; the
 * turn then ends as "not saved", with the rig's answer still shown.
 */
internal class LocalSaveRefused(readOnly: Boolean) : Exception(
    if (readOnly) "samtalen er slettet eller skrivebeskyttet på denne pc" else "beskeden kunne ikke skrives i databasen",
)

/**
 * [takesMessages]: whether the conversation can be written to now; if it can, the write itself
 * failed (N13 on #2668). Every save says it, so none can blame the conversation by default
 * (P2.2 on #2679).
 */
internal fun requireSaved(ok: Boolean, takesMessages: () -> Boolean) {
    if (!ok) throw LocalSaveRefused(readOnly = !takesMessages())
}

/**
 * P2.1 on #2679: a reply this pc cannot store is still the turn's answer. [afterwards] (the
 * conversation's route) runs whatever the save did, and the failure is given back to be shown,
 * not thrown past what follows (O5: the rig's record of a cloud answer).
 */
internal fun saveReply(save: () -> Unit, afterwards: () -> Unit): Exception? {
    val failure = try { save(); null } catch (e: Exception) { e }
    afterwards()
    return failure
}

/**
 * #2663 rev. 1 (P2.3): the record a card chain carries, from the turn that proposed the first
 * card to the chain's final answer. A next card keeps it; the final answer takes it (and the
 * chain lets go of it); a released card drops it. The final answer is saved under the turn's
 * reply id ([finalPlan]).
 */
internal class DesktopCardChain {
    var record: dk.ternedal.modelrig.desktop.net.RecordedTurn? = null
        private set

    /** The turn proposed a card: its record (null: the turn was not recorded). */
    fun park(turnRecord: dk.ternedal.modelrig.desktop.net.RecordedTurn?) { record = turnRecord }

    /** The rig answered a decision. Another card keeps the record (null back); a final answer takes it. */
    fun answered(anotherCard: Boolean): dk.ternedal.modelrig.desktop.net.RecordedTurn? {
        if (anotherCard) return null
        val r = record
        record = null
        return r
    }

    /** The card was released without an answer (expired, gone, no longer active). */
    fun release() { record = null }

    companion object {
        /** What the chain's final answer saves: the rig's answer under the turn's reply id, the refusal line a note. */
        fun finalPlan(record: dk.ternedal.modelrig.desktop.net.RecordedTurn?, shown: String, answer: String, followUp: String?): DesktopToolSave.Plan =
            DesktopToolSave.plan(
                shown = shown, recorded = record != null, answer = answer, followUp = followUp,
                replyId = record?.let { dk.ternedal.modelrig.desktop.net.ConversationClient.replyMessageId(it.clientMessageId) }.orEmpty(),
            )
    }
}

/**
 * #2663 rev. 1 (P2.1): a deletion the rig answered for a conversation, marked here only when it
 * is the rig's own 410 ([dk.ternedal.modelrig.desktop.net.ConversationGoneException.fromRig]) and
 * the authority's own read confirms it ([confirm]), on the rig the turn or card ran on. Used by
 * the tool turn and by the card's decision. A worker's 410 (an expired card) is not this
 * exception and marks nothing. Any failure on the way leaves the conversation unmarked.
 */
internal object DesktopConfirmedDeletion {
    fun mark(err: Throwable?, ref: String?, rigKey: String?, confirm: (String) -> Boolean, mark: (String) -> Boolean): Boolean {
        if (err !is dk.ternedal.modelrig.desktop.net.ConversationGoneException || !err.fromRig) return false
        if (ref == null || rigKey == null) return false
        return runCatching { confirm(ref) && mark(rigKey) }.getOrDefault(false)
    }
}
