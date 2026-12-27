package dk.ternedal.modelrig.logic

/**
 * What the chat says when Ollama Cloud itself refuses a direct cloud turn.
 *
 * The phone sends those turns straight to the cloud with its own key; the rig is not part of
 * them. Read by the status number alone, a 401 told the user to pair the phone again, a 403
 * that the rig's tool layer was off, and a 503 to look at Ollama on the machine at home
 * (review 6444632593 on #2660, N1).
 */
object CloudFailureText {
    /** The text CloudClient.chatStream throws for a refusal, and the only one [of] reads. */
    private val FAILED = Regex("""cloud chat failed \((\d{3})\)""")

    /** The sentence for a cloud turn without a connection, or one that lost it. */
    fun connection(connected: Boolean): String =
        if (connected) "Forbindelsen til Ollama Cloud blev afbrudt. Prøv igen."
        else "Kan ikke få forbindelse til Ollama Cloud. Tjek telefonens internet."

    /** The sentence for a refusal from the cloud; null when [message] is about something else. */
    fun of(message: String): String? {
        val status = FAILED.matchEntire(message)?.groupValues?.get(1)?.toInt() ?: return null
        return when (status) {
            401 -> "Ollama Cloud afviste cloud-nøglen. Tjek den under Indstillinger."
            // The status does not say which: the key's rights, the account or the model.
            403 -> "Ollama Cloud gav ikke adgang. Tjek cloud-nøglen under Indstillinger, og om din konto må bruge modellen."
            // Usually an unknown model, but the status does not prove it (review 6506479342, P2.1).
            404 -> "Ollama Cloud svarede \"ikke fundet\" (404). Tjek cloud-modellen, eller prøv igen senere."
            429 -> "Ollama Cloud begrænser forespørgsler lige nu. Vent lidt, eller vælg din rig."
            in 500..599 -> "Ollama Cloud svarer ikke lige nu. Prøv igen om lidt, eller vælg din rig."
            else -> "Ollama Cloud afviste beskeden (fejl $status)."
        }
    }
}
