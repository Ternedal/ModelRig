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
