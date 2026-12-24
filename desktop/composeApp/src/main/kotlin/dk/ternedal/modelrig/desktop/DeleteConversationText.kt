package dk.ternedal.modelrig.desktop

/**
 * What the dialog says before a conversation is deleted. The same rule as on the phone (Anders
 * 24/12, #2541): it is deleted here and on the rig, at a later sync if the rig cannot be reached
 * now, and another device removes its own copy once the rig has told it so. An unbound
 * conversation may never have been on a rig, or be bound by a sync while the dialog is open, so
 * it gets the same sentence with an "if". After it, only what is known is said: no answer does
 * not mean that the rig did not delete.
 */
internal object DeleteConversationText {
    const val TITLE = "Slet samtalen?"
    const val RIG_LATER = "Slettet på computeren. Riggen har ikke bekræftet sletningen endnu. Computeren tjekker igen, næste gang samtalerne åbnes."

    fun removed(count: Int): String =
        if (count == 1) "1 samtale var slettet på riggen og er nu også fjernet her."
        else "$count samtaler var slettet på riggen og er nu også fjernet her."

    fun body(title: String, deletedOnRig: Boolean): String {
        val name = title.ifBlank { "Samtalen" }
        return if (deletedOnRig) "“$name” er allerede slettet på riggen. Slettes den også her, forsvinder den fra computeren. Det kan ikke fortrydes."
        else "“$name” slettes fra computeren. Har riggen den også, slettes den dér, når riggen kan nås. " +
            "Dine andre enheder fjerner så deres kopi, næste gang samtalerne åbnes dér. Det kan ikke fortrydes."
    }
}
