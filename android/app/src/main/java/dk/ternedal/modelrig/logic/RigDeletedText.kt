package dk.ternedal.modelrig.logic

/**
 * U1-S3c: the app's own sentences for a conversation the rig reported deleted. It is read-only from
 * then on, and removed here the next time the list is opened (Anders 24/12, #2541: "Slet" also
 * removes the copy on the other devices).
 */
object RigDeletedText {
    const val ROW = "Slettet på rig'en · forsvinder herfra"
    const val BANNER = "Samtalen er slettet på rig'en. Du kan ikke skrive i den, og telefonen fjerner den herfra, når samtalerne åbnes."
    const val NOT_REMOVED = "Samtaler, der er slettet på rig'en, kunne ikke fjernes her. Telefonen prøver igen, næste gang samtalerne åbnes."
    const val PLACEHOLDER = "Slettet på rig'en — kun læsning"

    fun removed(count: Int): String =
        if (count == 1) "✓ 1 samtale var slettet på rig'en og er nu også fjernet her."
        else "✓ $count samtaler var slettet på rig'en og er nu også fjernet her."
}
