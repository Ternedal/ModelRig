package dk.ternedal.modelrig.logic

/**
 * U5-V6b: what "Slet" in the conversation list does, said before it is done.
 *
 * It removes the conversation here and on the rig (Anders 24/12, #2541). A rig that cannot be
 * reached now gets it at a later sync ([ConversationSync]), and it does not come back meanwhile.
 * Another device removes its own copy once the rig has told it so ([RigDeletedText], Anders 24/12).
 * An unbound conversation may never have been on a rig, or be bound by a sync while the dialog
 * is open, so both get the same sentence with an "if": whatever the binding is or becomes, it stays
 * true. After it, only what is known is said: no answer does not mean that the rig did not delete.
 */
object DeleteConversationText {
    const val TITLE = "Slet samtalen?"
    const val KEEP = "Behold"
    const val DELETE = "Slet"
    const val FAILED = "Samtalen kunne ikke slettes. Prøv igen."
    const val ALREADY_GONE = "Samtalen var allerede slettet på telefonen."
    const val RIG_LATER = "Slettet på telefonen. Riggen har ikke bekræftet sletningen endnu. Telefonen tjekker igen, næste gang samtalerne åbnes."

    /** Null: there is nothing to ask about, the conversation is already gone from the phone. */
    fun body(title: String, binding: RecordedRigTurn.Binding): String? {
        val name = title.ifBlank { "(uden titel)" }
        return when (binding) {
            RecordedRigTurn.Binding.Gone -> null
            RecordedRigTurn.Binding.DeletedOnRig -> "“$name” slettes fra telefonen. Det kan ikke fortrydes."
            RecordedRigTurn.Binding.Unbound, is RecordedRigTurn.Binding.Bound ->
                "“$name” slettes fra telefonen. Har riggen den også, slettes den dér, når riggen kan nås. " +
                    "Dine andre enheder fjerner deres kopi, når de hører det fra riggen. Kopien kan blive liggende på en enhed " +
                    "med en ældre app, eller som er parret på ny. Det kan ikke fortrydes."
        }
    }
}
