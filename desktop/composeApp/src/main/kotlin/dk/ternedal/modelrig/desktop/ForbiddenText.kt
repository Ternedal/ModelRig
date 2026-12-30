package dk.ternedal.modelrig.desktop

/**
 * What a 403 means, as far as the status can say.
 *
 * Every 403 used to be explained as the tool layer being off. The rig also answers 403 to a
 * device without a grant, to an action that is kept on the rig itself and to documents that may
 * not go to the cloud, and starting the worker with other settings helps none of them. The egress
 * lock and the local-model proof have their own sentences and never get here as a bare status.
 *
 * The desktop also asks an Ollama of its own and Ollama Cloud directly, and the message does not
 * say which server refused. So [REFUSED] names none (review 6552313104 on #2778).
 */
internal object ForbiddenText {
    private val FORBIDDEN = Regex("""([a-zA-Z /]+) failed \(403\)""")
    // Turns that use a tool, and only the rig has those. Reading the audit is not one.
    private val TOOLS = setOf("tools chat", "tools confirm")

    const val TOOL_LAYER_OFF = "Tool-laget er slået fra på rig'en. Start workeren med KALIV_TOOLS_ENABLED=1."

    /** The tool turn has other reasons too, so the switch is a thing to look at and not the cause. */
    const val TOOLS_REFUSED =
        "Rig'en afviste værktøjerne (403). Tjek, at tool-laget er slået til (KALIV_TOOLS_ENABLED=1)."

    const val REFUSED =
        "Adgang nægtet (403). Serveren afviste det. Er det riggen, kan enheden mangle en tilladelse."

    /** The sentence for [message], or null when it is not about a 403. */
    fun of(message: String): String? = when {
        message.contains("tool layer is disabled") -> TOOL_LAYER_OFF
        FORBIDDEN.matchEntire(message)?.groupValues?.get(1) in TOOLS -> TOOLS_REFUSED
        message.contains("(403)") -> REFUSED
        else -> null
    }
}
