package dk.ternedal.modelrig.net

/**
 * Operator-facing client error text (#779 pkt. 7/8 class on Android).
 *
 * HTTP failures carry operation + status. A server `detail`/`error` is kept
 * only when it is a plain machine code such as `queue_full` or a reason code;
 * free text, HTML, JSON fragments, paths, URLs and exception strings are
 * dropped. Streamed `error` fields are reported as a remote error, never
 * echoed. Same rule as the desktop clients after #2519.
 */
internal object ClientErrorText {
    private val CODE = Regex("^[a-z0-9_]{1,64}$")

    /** `": <code>"` when [detail] is a plain machine code, otherwise empty. */
    fun codeSuffix(detail: String?): String =
        detail?.trim()?.takeIf { CODE.matches(it) }?.let { ": $it" }.orEmpty()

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
