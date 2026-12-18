package dk.ternedal.modelrig.ui

import dk.ternedal.modelrig.net.Agent3TaskHttpException
import dk.ternedal.modelrig.net.ModelRigException
import dk.ternedal.modelrig.net.RigRefusalText
import dk.ternedal.modelrig.net.RigRefusedException

/** A failure whose message was written by the app itself and may be shown verbatim. */
internal class UserFacingException(message: String) : RuntimeException(message)

/**
 * Operator-facing text for a caught [Throwable] (#779 pkt. 7/8, #1344 class).
 *
 * Only messages the app authored are shown: [ModelRigException] (the net
 * clients build these from operation + status or their own validation text,
 * never from server bodies -- #2520), [Agent3TaskHttpException] and
 * [UserFacingException]. Transport failures get a neutral connection hint;
 * any other exception (JSON, platform, library, IllegalState...) shows only
 * [fallback], because its message can quote payloads, URIs, paths or hosts.
 * Type-based, not text-based: no message content is inspected.
 *
 * A [RigRefusedException] is the rig refusing (the egress lock). It is worded from its code,
 * by the app's own sentence for that code, and never falls back: a security decision must not
 * be shown as "something failed". Its message is not read. What was refused ([RigRefusedException.act])
 * picks the sentence: a refused save says that nothing was saved.
 */
internal fun safeErrorText(err: Throwable, fallback: String): String = when (err) {
    is RigRefusedException -> RigRefusalText.of(err.refusal, err.act)
    // The app's own sentences, chosen by reason code (U1-S3).
    // The app's own sentences, chosen by reason code -- never the exception's message.
    is dk.ternedal.modelrig.net.ConversationTurnRefusedException ->
        dk.ternedal.modelrig.net.ConversationTurnRefusedException.textFor(err.reason)
    is dk.ternedal.modelrig.net.ConversationGoneException -> dk.ternedal.modelrig.net.ConversationGoneException.TEXT
    is ModelRigException, is Agent3TaskHttpException, is UserFacingException ->
        err.message?.takeIf { it.isNotBlank() } ?: fallback
    is java.io.IOException -> "$fallback — forbindelsen til rig'en fejlede."
    else -> fallback
}

/**
 * The refusal's own sentence, or [otherwise] for every other failure.
 *
 * For a place that shows one fixed sentence whatever went wrong: it keeps that sentence for
 * everything except the rig refusing, which is a decision and is said as one.
 */
internal fun refusalTextOr(err: Throwable, otherwise: String): String =
    if (err is RigRefusedException) RigRefusalText.of(err.refusal, err.act) else otherwise

/** True when [err]'s message is app-authored and safe to map or show. */
internal fun hasAppAuthoredMessage(err: Throwable): Boolean =
    err is ModelRigException || err is Agent3TaskHttpException || err is UserFacingException
