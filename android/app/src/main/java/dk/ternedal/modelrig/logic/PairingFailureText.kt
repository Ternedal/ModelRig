package dk.ternedal.modelrig.logic

/**
 * What the phone says when the rig does not accept a pairing. A refused code was shown as
 * "pairing failed (401)". The rig answers 401 for a code it does not know, one already used and
 * one that has run out (handlers.go handlePairClaim), and the phone cannot tell which.
 */
object PairingFailureText {
    private val FAILED = Regex("""pairing failed \((\d{3})\)""")

    /** The sentence for ModelRigClient.claimPairing's refusal; null when [message] is something else. */
    fun of(message: String): String? = when (FAILED.matchEntire(message)?.groupValues?.get(1)) {
        null -> null
        "401" -> "Riggen godtog ikke koden. Den er forkert, allerede brugt eller udløbet. Lav en ny kode på riggen."
        "429" -> "For mange forsøg på kort tid. Vent lidt, og prøv igen."
        else -> "Riggen kunne ikke gennemføre parringen. Prøv igen med en ny kode."
    }
}
