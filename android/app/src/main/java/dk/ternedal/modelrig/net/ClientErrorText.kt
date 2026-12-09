package dk.ternedal.modelrig.net

/**
 * Operator-facing client error text (#779 pkt. 7/8 class on Android).
 *
 * HTTP failures carry operation + status only. Nothing the server sent -- raw
 * body, JSON `detail`/`error`, streamed `error` -- is put in the message,
 * however code-like it looks (a shape filter would let `secret_token_abc123`
 * through). Client-authored hints stay. Structured server codes that logic
 * needs (e.g. the Agent 3 task `reason`) travel in typed fields, never in
 * the text. Same rule as the desktop clients after #2519.
 */
/**
 * A payload that failed client-side validation. The operator-facing message is
 * bounded ("<operation> failed (invalid response)"); the rule that fired --
 * which may quote server values such as an unknown schema or state -- stays
 * in [diagnostic] for tests and debugging and is never displayed.
 */
class ModelRigProtocolException(operation: String, val diagnostic: String) :
    ModelRigException("$operation failed (invalid response)")

internal object ClientErrorText {
    fun remote(operation: String): String = "$operation failed (remote error)"

    /**
     * The message of [err] when it is client-authored (a [ModelRigException]),
     * otherwise a bounded stand-in. Used where one client error is composed
     * from another, so foreign exception text is never wrapped into a trusted
     * type.
     */
    fun authoredOr(err: Throwable, fallback: String): String = when (err) {
        is ModelRigException -> err.message?.takeIf { it.isNotBlank() } ?: fallback
        is java.io.IOException -> "$fallback (forbindelsen fejlede)"
        else -> fallback
    }

    /**
     * Runs a client call so that transport and JSON-decoding exceptions surface
     * as bounded text. OkHttp messages can carry the rig's host/port or URL,
     * and `JSONException` messages quote the offending payload; screens that
     * show `Throwable.message` then only ever see the operation name.
     */
    inline fun <T> bounded(operation: String, block: () -> T): T = try {
        block()
    } catch (e: ModelRigException) {
        throw e
    } catch (e: java.io.IOException) {
        throw ModelRigException("$operation unavailable")
    } catch (e: org.json.JSONException) {
        throw ModelRigException("$operation failed (invalid response)")
    }
}
