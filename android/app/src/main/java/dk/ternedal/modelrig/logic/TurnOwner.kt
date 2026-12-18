package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.MediaJobRef

/**
 * U1-S3c (P2.4 on #2629, rev. 2): what a text turn owns, apart from the list on screen.
 *
 * The turn's reply (its text and media references) is collected here, whatever the screen
 * shows, and that is what is saved to the turn's conversation. The screen is touched only
 * while it still shows the turn's conversation in the same navigation: any switch (A → B,
 * and A → B → A, since each switch moves the revision) ends the turn's say over the list and
 * its say over a confirmation card. The reply is still saved where it belongs.
 */
class TurnOwner(private val navigationAtStart: Int, val conversation: Long?) {
    private val text = StringBuilder()

    @Volatile
    var mediaJobs: List<MediaJobRef> = emptyList()

    fun append(delta: String) {
        synchronized(text) { text.append(delta) }
    }

    fun text(): String = synchronized(text) { text.toString() }

    /** Whether the screen still shows this turn: same navigation, same conversation. */
    fun owns(navigationNow: Int, shownConversation: Long?): Boolean =
        navigationNow == navigationAtStart && shownConversation == conversation
}
