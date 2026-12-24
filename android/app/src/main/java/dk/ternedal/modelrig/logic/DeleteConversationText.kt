package dk.ternedal.modelrig.logic

/**
 * U5-V6b: what "Slet" in the conversation list does, said before it is done.
 *
 * It removes this phone's copy only. While the rig still holds the conversation, the next
 * pull ([ConversationSync]) creates it here again, so the text must not promise more.
 */
object DeleteConversationText {
    const val TITLE = "Slet samtalen her?"
    const val KEEP = "Behold"
    const val DELETE = "Slet"
    const val FAILED = "Samtalen kunne ikke slettes. Prøv igen."

    fun body(title: String, binding: RecordedRigTurn.Binding): String {
        val name = title.ifBlank { "(uden titel)" }
        return when (binding) {
            is RecordedRigTurn.Binding.Bound ->
                "“$name” slettes kun fra telefonen. Riggen kan stadig have den, og så kan den komme tilbage her."
            RecordedRigTurn.Binding.Unbound, RecordedRigTurn.Binding.DeletedOnRig, RecordedRigTurn.Binding.Gone ->
                "“$name” slettes fra telefonen. Det kan ikke fortrydes."
        }
    }
}
