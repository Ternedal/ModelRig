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
        if ('@' in id || !digits.all { it in '0'..'9' } || digits.length > 18) return null
        return id to digits.toLong()
    }
}
