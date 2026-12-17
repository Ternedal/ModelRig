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
     * the line for a refused later model call.
     *
     * When nothing was refused this is the answer itself, untouched -- also an answer that is
     * only whitespace, which the screen handled before this existed and still handles the same
     * way (#2586 delta review: the first version turned such an answer into an empty string).
     */
    fun answerText(turn: ToolTurn): String {
        val line = followUp(turn) ?: return turn.answer
        return if (turn.answer.isBlank()) line else turn.answer + "\n\n" + line
    }

    /**
     * The rig's lines under the answer to an approved card: the media refusal of the turn after
     * the approval, then a refused later model call (#2585).
     *
     * The media line is the same [MediaRefusalNotice] the ordinary send shows (handoff on #2419,
     * review 6381593377 on #2612: the confirm path used to drop it, so the phone said only
     * "Billedet kunne ikke laves." without the rig's code). [carriedJobs] is the turn's job union
     * across the card ([MediaTurnJobs.across]): a picture already queued, before or after the
     * card, means its bubble is the answer and no refusal line is shown, as on the ordinary send.
     * The device's own lines (a timer) come from the caller and go first.
     */
    fun afterConfirmation(next: ToolTurn?, carriedJobs: Int): List<String> = listOfNotNull(
        next?.let { MediaRefusalNotice.text(it.mediaRefusals, carriedJobs) },
        followUp(next),
    )
}
