package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.Agent3Exception
import dk.ternedal.modelrig.desktop.net.Agent3TaskHttpException
import dk.ternedal.modelrig.desktop.net.ToolsException

/**
 * Operator-facing text for a caught [Throwable] on the Agent 3 / tool
 * surfaces (#779 pkt. 7/8; desktop twin of Android's safeErrorText, #2521).
 *
 * Only client-authored types are shown verbatim: [Agent3Exception] (status or
 * client validation text; protocol failures are bounded by construction,
 * #2519 removed bodies), [Agent3TaskHttpException] and [ToolsException].
 * Transport failures get a neutral connection hint; every other exception
 * (serialization, JDK, IllegalState ...) shows only [fallback]. Type-based:
 * no message content is inspected.
 */
internal fun desktopSafeErrorText(err: Throwable, fallback: String): String = when (err) {
    is Agent3Exception, is Agent3TaskHttpException, is ToolsException ->
        err.message?.takeIf { it.isNotBlank() } ?: fallback
    is java.io.IOException -> "$fallback — forbindelsen til rig'en fejlede."
    else -> fallback
}
