package dk.ternedal.modelrig.ui.chat

import dk.ternedal.modelrig.net.RigRefusalText
import dk.ternedal.modelrig.net.ToolTurn

/**
 * What an answered turn says when the rig refused a later model call of it (#2585).
 *
 * Work was already queued, so the turn stands with its answer and its job. The refusal is
 * a security decision of the rig and must not be less durable than the job it sits next to:
 * it is part of the turn's WORDS, not a line beside them. The words of a turn are what the
 * chat screen shows and what it saves, so the refusal is still there when the conversation
 * is opened again (#2586 review, P2: as a notice beside the answer it was shown once and
 * never saved).
 *
 * Pure: no Compose, no network. The sentence is the app's own; the rig contributes a code.
 */
object TurnNotices {
    /** The line for a refused later model call, or null. */
    fun followUp(turn: ToolTurn?): String? = turn?.refusal?.let(RigRefusalText::followUp)

    /**
     * The words of an answered turn, as shown and as saved: the rig's answer and, under it,
     * the line for a refused later model call. Exactly the answer when nothing was refused.
     */
    fun answerText(turn: ToolTurn): String =
        listOfNotNull(turn.answer.takeIf { it.isNotBlank() }, followUp(turn)).joinToString("\n\n")
}
