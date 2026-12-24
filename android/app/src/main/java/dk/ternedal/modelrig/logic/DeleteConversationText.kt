package dk.ternedal.modelrig.logic

/**
 * U5-V6b: what "Slet" in the conversation list does, said before it is done.
 *
 * It removes this phone's copy only. While the rig still holds the conversation, the next
 * pull ([ConversationSync]) creates it here again. The phone knows for sure that the rig does
 * not only when the rig has said so ([RecordedRigTurn.Binding.DeletedOnRig], never cleared).
 * An unbound conversation may be bound by a sync while the dialog is open, so it gets the same
 * sentence as a bound one: whatever the binding becomes, the sentence shown stays true.
 */
object DeleteConversationText {
    const val TITLE = "Slet samtalen her?"
    const val KEEP = "Behold"
    const val DELETE = "Slet"
    const val FAILED = "Samtalen kunne ikke slettes. Prøv igen."
    const val ALREADY_GONE = "Samtalen var allerede slettet på telefonen."

    /** Null: there is nothing to ask about, the conversation is already gone from the phone. */
    fun body(title: String, binding: RecordedRigTurn.Binding): String? {
        val name = title.ifBlank { "(uden titel)" }
        return when (binding) {
            RecordedRigTurn.Binding.Gone -> null
            RecordedRigTurn.Binding.DeletedOnRig -> "“$name” slettes fra telefonen. Det kan ikke fortrydes."
            RecordedRigTurn.Binding.Unbound, is RecordedRigTurn.Binding.Bound ->
                "“$name” slettes kun fra telefonen. Har riggen en kopi, kan samtalen komme tilbage her."
        }
    }
}
