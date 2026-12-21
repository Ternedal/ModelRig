package dk.ternedal.modelrig.logic

/**
 * U1-S3f rev. 1 (ChatGPT review 6429113092 on #2649): what a finished tool turn saves.
 *
 * The reply's client id is the id the rig records the turn's FINAL answer under, so only that
 * answer may take it:
 * - P2.1: a parked turn (a card) has no answer yet. Media it queued before the card are kept as
 *   a local note without the id, as media carried to a next card are; otherwise the final
 *   answer would find the id taken and its words would not be saved.
 * - P2.2: for a recorded turn, the rig records the answer and its media, not this device's line
 *   for a refused later model call (#2585). The row under the id holds the rig's answer, and the
 *   line is a separate local note, so a sync that brings the rig's copy cannot remove it.
 */
object RecordedToolSave {
    data class Plan(val replyText: String, val replyId: String?, val note: String?)

    /**
     * [shown] is the text the turn showed (the answer and any line under it, or a partial
     * text after a Stop); [complete] the turn ended without an error; [answer] and [followUp]
     * the rig's answer and this device's line, when the turn was answered.
     */
    fun plan(
        shown: String,
        parked: Boolean,
        recorded: Boolean,
        complete: Boolean,
        answer: String?,
        followUp: String?,
        replyId: String,
        clean: (String) -> String,
    ): Plan = when {
        parked -> Plan(shown, null, null)
        recorded && complete && answer != null && followUp != null -> Plan(clean(answer), replyId, followUp)
        else -> Plan(shown, replyId, null)
    }
}
