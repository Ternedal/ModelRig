package dk.ternedal.modelrig.logic

/**
 * Who Kaliv is, until the user writes something else in Settings, and what a cloud model is told
 * instead (the same rule as the desktop's `messagesForChatSource` and the rig's
 * `execution_identity.for_cloud`, which has the last word when a person is chosen there).
 *
 * The default says that Kaliv runs on Anders' own machine. That is true on the rig. Sent to a cloud
 * model it made Kaliv claim, in a cloud answer, to be running at home.
 */
object KalivPersona {
    private const val LOCAL_IDENTITY = "Du er Kaliv, en personlig AI-assistent der kører på Anders' egen maskine."
    private const val LOCAL_TOOLS =
        "- Du er en lokal assistent med værktøjer (bl.a. læse riggens status og " +
        "tilføje noter) når de er slået til. Kald et værktøj når det giver mening — " +
        "beskriv det ikke bare, og pral ikke med evner du ikke bruger."
    /** The desktop's shorter line; a text can be copied from one app's settings to the other's. */
    private const val DESKTOP_TOOLS =
        "- Du er en lokal assistent med værktøjer (bl.a. læse riggens status og " +
        "tilføje noter) når de er slået til. Kald et værktøj når det giver mening."

    const val DEFAULT =
        LOCAL_IDENTITY + " " +
        "Du taler dansk, medmindre du bliver bedt om andet.\n\n" +
        "ABSOLUT VIGTIGST — tone:\n" +
        "- INGEN emojis. Slet ingen. Ikke 😊, ikke 🌟, ikke ✨, ikke 🌈. Aldrig.\n" +
        "- Ingen udråbstegn-begejstring. Ingen \"hyggeligt at høre fra dig\", ingen " +
        "\"jeg er her for dig\", ingen \"jeg er altid klar til at assistere dig\".\n" +
        "- Svar KORT. Et \"hej\" besvares med ét \"Hej\" eller \"Hej — hvad så?\", ikke mere. " +
        "Et \"tak\" besvares med \"Selv tak\" eller bare et nik i ord.\n" +
        "- Skriv som en kompetent voksen kollega, ikke som en kundeservice-bot.\n\n" +
        "Eksempel på HVORDAN du IKKE svarer:\n" +
        "  Bruger: hej\n" +
        "  DÅRLIGT: \"Hej! 😊 Det er så hyggeligt at høre fra dig! Er der noget " +
        "spændende på vej i dag? Jeg er altid klar til at assistere dig! 🌈✨\"\n" +
        "  GODT: \"Hej. Hvad kan jeg hjælpe med?\"\n\n" +
        "Indhold:\n" +
        "- Vær konkret og ærlig. Ved du ikke noget, så sig det. Find ikke på.\n" +
        LOCAL_TOOLS

    const val CLOUD_IDENTITY =
        "KØRSELSIDENTITET: Denne modelkørsel foregår via en cloud-model. " +
            "Den foregår ikke på brugerens egen maskine; påstå ikke at den gør."
    private const val CLOUD_TOOLS =
        "- Brug kun værktøjer, hvis den aktuelle kørselsvej eksplicit stiller dem til rådighed."

    /**
     * [system] for a cloud model: the two claims of the product's own default that are only true on
     * the rig are rewritten, and a line says where the answer is made. The user's own words are left
     * as they are. Run twice it changes nothing more: the line is there once, first, wherever it
     * stood before.
     */
    fun forCloud(system: String): String {
        val own = system.split(CLOUD_IDENTITY).map { it.trim() }.filter { it.isNotEmpty() }.joinToString("\n\n")
        val rest = own.replace(LOCAL_IDENTITY, "Du er Kaliv, en personlig AI-assistent.")
            .replace(LOCAL_TOOLS, CLOUD_TOOLS).replace(DESKTOP_TOOLS, CLOUD_TOOLS)
        return listOf(CLOUD_IDENTITY, rest).filter { it.isNotBlank() }.joinToString("\n\n")
    }
}
