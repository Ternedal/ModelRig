package dk.ternedal.modelrig.desktop

/**
 * Text form of one persisted revision floor: "<runId>@<revision>".
 *
 * Decoding is strict and never throws: anything that is not exactly a
 * non-empty run id, "@", and a non-negative decimal revision reads as "no
 * floor", which only means the next response is admitted -- the same as a
 * fresh install. It can never lower a floor the running guard already holds.
 */
object TaskRevisionFloorCodec {
    fun encode(runId: String, revision: Long): String? {
        val id = runId.trim()
        if (id.isEmpty() || '@' in id || revision < 0) return null
        return "$id@$revision"
    }

    fun decode(text: String?): Pair<String, Long>? {
        val raw = text?.trim().orEmpty()
        val at = raw.lastIndexOf('@')
        if (at <= 0 || at == raw.length - 1) return null
        val id = raw.substring(0, at)
        val digits = raw.substring(at + 1)
        if ('@' in id || !digits.all { it in '0'..'9' }) return null
        // Every value encode() accepts (0..Long.MAX_VALUE) decodes; anything
        // beyond Long overflows to null instead of throwing (#2517 review).
        val revision = digits.toLongOrNull() ?: return null
        return id to revision
    }
}

/**
 * Writes the published task's floor and remembers whether that succeeded.
 *
 * A floor that could not be written gives no rollback protection after a
 * restart, so [durable] turns false and the screen says so instead of
 * implying protection it does not have (#2517 review). Every later publish
 * retries until a write succeeds; an unchanged value is not rewritten.
 */
class TaskRevisionFloorPersistence(private val write: (String) -> Boolean) {
    private var lastWritten: String? = null

    /** False while the newest published floor is not on disk. */
    var durable: Boolean = true
        private set

    @Synchronized
    fun record(runId: String, revision: Long): Boolean {
        val value = TaskRevisionFloorCodec.encode(runId, revision) ?: run {
            durable = false
            return false
        }
        // Skip only a value that is on disk AND whose write is still the latest
        // outcome; after any failure, retry even a previously written value
        // (#2517 re-review: A ok, B failed, A again must be rewritten).
        if (value == lastWritten && durable) return true
        val ok = try {
            write(value)
        } catch (e: Exception) {
            false
        }
        if (ok) lastWritten = value
        durable = ok
        return ok
    }
}
