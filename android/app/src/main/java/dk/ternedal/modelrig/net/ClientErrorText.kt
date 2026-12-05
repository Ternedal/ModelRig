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
internal object ClientErrorText {
    fun remote(operation: String): String = "$operation failed (remote error)"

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
