package dk.ternedal.modelrig.desktop

/**
 * Product-authoritative presentation for desktop computer-use while no live
 * execution/viewport contract is wired into this client.
 *
 * The worker may support browser-use independently; that does not authorize the
 * desktop UI to simulate a run or claim remote control. Until the desktop owns
 * real run state, viewport evidence and confirmation outcomes, every execution
 * affordance stays fail-closed.
 */
internal class KalivComputerUsePresentation private constructor(
    val title: String,
    val detail: String,
) {
    // Fixed, not parameters (#2656 review P2-N1b): no constructor, copy() or caller can set
    // them. The class is not a data class and has one instance, below.
    val executionEnabled: Boolean get() = false
    val showLiveViewport: Boolean get() = false
    val showApproval: Boolean get() = false
    val claimsLiveControl: Boolean get() = false

    internal companion object {
        val Unavailable = KalivComputerUsePresentation(
            title = "Computer-use er ikke tilgængelig endnu",
            detail = "Desktop er endnu ikke koblet til den rigtige browser-kørsel. " +
                "Kaliv viser derfor ikke en simuleret kørsel som om den var live.",
        )
    }
}

internal fun presentComputerUse(): KalivComputerUsePresentation = KalivComputerUsePresentation.Unavailable
