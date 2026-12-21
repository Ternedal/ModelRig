package dk.ternedal.modelrig.logic

/**
 * U1-S3c (P2.4 on #2629, rev. 3): who a confirmation card belongs to, fixed when the card is
 * proposed: the conversation, the navigation revision it was proposed in, and the rig that
 * issued it. A decision is sent only to that rig, and only while the screen still shows that
 * conversation in that navigation and the app still points at that rig. A card the chosen
 * decision chains to keeps the same owner.
 */
data class CardOwner(
    val conversation: Long?,
    val navigation: Int,
    val rigBase: String,
    val rigToken: String?,
    // U1-S3f: the record the card's turn ran with (null: an unrecorded turn). A recorded
    // turn's card is confirmed with its headers (#2628 section 14).
    val record: dk.ternedal.modelrig.net.RecordedTurn? = null,
) {
    fun allows(shownConversation: Long?, navigationNow: Int, rigBaseNow: String, rigTokenNow: String?): Boolean =
        shownConversation == conversation && navigationNow == navigation &&
            rigBaseNow.trimEnd('/') == rigBase.trimEnd('/') && rigTokenNow == rigToken
}
