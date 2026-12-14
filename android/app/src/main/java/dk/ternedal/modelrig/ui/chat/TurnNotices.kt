package dk.ternedal.modelrig.ui.chat

import dk.ternedal.modelrig.net.RigRefusalText
import dk.ternedal.modelrig.net.ToolTurn

/**
 * Every line that belongs under an answered turn's answer (#2585).
 *
 * Two things can be true of a turn that still has an answer: the rig refused a picture or a
 * clip ([MediaRefusalNotice]), and the rig refused a later model call of the turn after work
 * was already queued (the turn's `refusal`). Neither may disappear behind the answer, and the
 * second must not hide the first.
 *
 * Pure: no Compose, no network. The sentences are the app's own; the rig contributes a code.
 */
object TurnNotices {
    /** Null when there is nothing to say. */
    fun text(turn: ToolTurn): String? =
        listOfNotNull(
            MediaRefusalNotice.text(turn.mediaRefusals, turn.mediaJobs.size),
            followUp(turn),
        ).joinToString("\n").ifEmpty { null }

    /** The line for a refused later model call alone, or null. Used where media lines are handled apart. */
    fun followUp(turn: ToolTurn?): String? = turn?.refusal?.let(RigRefusalText::followUp)
}
