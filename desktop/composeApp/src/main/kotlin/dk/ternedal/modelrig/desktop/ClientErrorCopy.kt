package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.ModelNotLocalText
import dk.ternedal.modelrig.desktop.net.RagStreamParser
import dk.ternedal.modelrig.desktop.net.RigRefusalText
import dk.ternedal.modelrig.desktop.net.ToolsClientErrors

/**
 * Last line of the operator-facing error boundary (#1375/#1379 class).
 *
 * The desktop clients build their exception text from a small vocabulary
 * ("<operation> failed (<status>)", "... (invalid response)", "<operation>
 * unavailable", a few fixed Danish stream texts). Anything outside that
 * vocabulary -- a JDK transport message with a URL, a serializer message, an
 * exception from a future code path -- is not shown verbatim; it becomes a
 * neutral sentence instead. Allow-list, not deny-list: a new client message
 * that should be visible must be added here on purpose.
 */
internal object ClientErrorCopy {
    const val NEUTRAL = "Uventet fejl fra rig'en (detaljer vises ikke her)."

    /**
     * Every operation name the desktop clients put in front of an outcome.
     * A semantic allow-list: an unknown first word never passes, even when the
     * rest of the message has the right shape. Kept in sync with the client
     * sources by ClientErrorCopyTest.
     */
    internal val operations = setOf(
        "chat", "chat stream", "delete", "models", "pull", "pull stream", "running models",
        "rag chat", "rag sources",
        "pair/start", "pair/claim", "tools chat", "tools confirm", "tools audit",
    )

    private val outcome = Regex(
        """^(failed \((\d{3}|invalid endpoint|invalid request|invalid response|remote error|worker error)\)|unavailable)$""",
    )

    private fun knownClause(text: String): Boolean = operations.any { op ->
        text.startsWith("$op ") && outcome.matches(text.removePrefix("$op "))
    }

    /** Wrappers ChatRouter puts in front of a client message. */
    private val prefixes = setOf(
        "all chat sources failed",
        "stream interrupted from LOCAL",
        "stream interrupted from CLOUD",
    )

    private val fixedTexts = setOf(
        RagStreamParser.INTERRUPTED,
        RagStreamParser.EMPTY,
        ToolsClientErrors.INTERRUPTED,
        ToolsClientErrors.PAIR_START_NEEDS_ADMIN_KEY,
        ToolsClientErrors.PAIR_CLAIM_REFUSED,
        ToolsClientErrors.PAIR_CLAIM_THROTTLED,
        ToolsClientErrors.PAIR_CLAIM_FAILED,
        RigRefusalText.MODEL_CLOUD,
        RigRefusalText.MODEL_NOT_LOCAL,
        RigRefusalText.EGRESS_LOCK,
        RigRefusalText.EGRESS_LOCK_INTERRUPTED,
        ModelNotLocalText.CLOUD,
        ModelNotLocalText.UNPROVEN,
    )

    /** The message itself when it is entirely known vocabulary, otherwise null. */
    fun safeOrNull(message: String): String? {
        if (message.isBlank() || message.length > 300) return null
        if (message in fixedTexts) return message
        val parts = message.split(": ")
        val head = parts.dropLast(1)
        val last = parts.last()
        if (!head.all { it in prefixes }) return null
        val lastOk = knownClause(last) || last in fixedTexts ||
            (head.isNotEmpty() && last == "none configured")
        return if (lastOk) message else null
    }

    fun boundedOrNeutral(message: String): String = safeOrNull(message) ?: NEUTRAL
}
