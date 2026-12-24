package dk.ternedal.modelrig.logic

/**
 * U5-V6b: what "Slet" in the conversation list does, said before it is done.
 *
 * It removes the conversation here and on the rig (Anders 24/12, #2541). A rig that cannot be
 * reached now gets it at a later sync ([ConversationSync]), and it does not come back meanwhile.
 * Another device that already has it keeps its own copy, marked as deleted (Anders 17/12).
 * An unbound conversation may be bound by a sync while the dialog is open, so it gets the same
 * sentence as a bound one: whatever the binding becomes, the sentence shown stays true.
 */
object DeleteConversationText {
    const val TITLE = "Slet samtalen?"
    const val KEEP = "Behold"
    const val DELETE = "Slet"
    const val FAILED = "Samtalen kunne ikke slettes. Prøv igen."
    const val ALREADY_GONE = "Samtalen var allerede slettet på telefonen."
    const val RIG_LATER = "Slettet på telefonen. Den er ikke slettet på riggen endnu; telefonen prøver igen, næste gang samtalerne åbnes."

    /** Null: there is nothing to ask about, the conversation is already gone from the phone. */
    fun body(title: String, binding: RecordedRigTurn.Binding): String? {
        val name = title.ifBlank { "(uden titel)" }
        return when (binding) {
            RecordedRigTurn.Binding.Gone -> null
            RecordedRigTurn.Binding.DeletedOnRig -> "“$name” slettes fra telefonen. Det kan ikke fortrydes."
            RecordedRigTurn.Binding.Unbound, is RecordedRigTurn.Binding.Bound ->
                "“$name” slettes fra telefonen og fra riggen. Er riggen slukket, sker det dér senere. " +
                    "Har du den på en anden enhed, bliver kopien dér. Det kan ikke fortrydes."
        }
    }
}
