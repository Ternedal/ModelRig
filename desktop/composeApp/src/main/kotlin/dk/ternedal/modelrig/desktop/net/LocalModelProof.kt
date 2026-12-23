package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull

/**
 * Is a model run by the Ollama daemon the desktop talks to, or forwarded by it (#2545)?
 *
 * A local Ollama daemon also runs Ollama Cloud models and forwards the prompt upstream, so
 * "the address is localhost" proves nothing about where the conversation goes. The rig
 * proves the model before it sends anything (backend `local_model_guard.go`, worker
 * `local_model.py`). A desktop set to "Direkte til Ollama" passes neither, and its local
 * source carries the whole conversation, so it needs the same proof here:
 *
 *   - the name is not cloud-tagged (`name:cloud`, `*-cloud`);
 *   - /api/tags lists it with `details.format == "gguf"`, a positive integer size and no
 *     non-empty `remote*` field;
 *   - /api/show reports `details.format == "gguf"`, a non-empty modelfile and no non-empty
 *     `remote*` field.
 *
 * The answers are read as the other two read them ([parse]): UTF-8, one document, no key twice.
 * Only the model's name leaves for the proof.
 */
internal object LocalModelProof {
    enum class Verdict { LOCAL, CLOUD_TAGGED, NOT_INSTALLED, NOT_LOCAL, UNVERIFIED }

    fun isCloudTagged(model: String): Boolean {
        val lowered = model.trim().lowercase(java.util.Locale.ROOT)
        val tag = if (':' in lowered) lowered.substringAfterLast(':') else ""
        return tag == "cloud" || lowered.endsWith("-cloud")
    }

    /** Ollama lists an untagged name as `name:latest`. */
    fun canonicalName(model: String): String =
        if (':' in model.substringAfterLast('/')) model else "$model:latest"

    /**
     * The metadata as the rig's guards read it (#2546 P2.3): valid UTF-8, one JSON document and
     * no key twice in an object at any level -- readers disagree on which of two wins. Null
     * otherwise, which proves nothing.
     */
    fun parse(bytes: ByteArray): JsonElement? = runCatching {
        val text = bytes.decodeToString(throwOnInvalidSequence = true)
        Json.parseToJsonElement(text).takeIf { onlyJsonLiterals(it) && !hasDuplicateKey(text) }
    }.getOrNull()

    private val literal = Regex("""null|true|false|-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?""")

    /** kotlinx reads any unquoted word as a primitive (`<html>`, `False`); JSON has only these. */
    private fun onlyJsonLiterals(value: JsonElement): Boolean = when (value) {
        is JsonArray -> value.all(::onlyJsonLiterals)
        is JsonObject -> value.values.all(::onlyJsonLiterals)
        is JsonPrimitive -> value.isString || literal.matches(value.content)
    }

    /** [text] is already known to be valid JSON, so strings and brackets are all there is to follow. */
    private fun hasDuplicateKey(text: String): Boolean {
        val open = ArrayDeque<MutableSet<String>?>() // the keys of each open object; null for an array
        var i = 0
        while (i < text.length) {
            when (text[i]) {
                '{' -> open.addLast(HashSet())
                '[' -> open.addLast(null)
                '}', ']' -> open.removeLast()
                '"' -> {
                    val start = i++
                    while (text[i] != '"') i += if (text[i] == '\\') 2 else 1
                    var next = i + 1
                    while (next < text.length && text[next].isWhitespace()) next++
                    if (next < text.length && text[next] == ':') {
                        // Decoded, so that an escaped spelling of the same key is the same key.
                        val key = Json.parseToJsonElement(text.substring(start, i + 1)).jsonPrimitive.content
                        if (open.last()?.add(key) == false) return true
                    }
                }
            }
            i++
        }
        return false
    }

    /** The inventory alone. LOCAL here means "ask /api/show", never a proof by itself. */
    fun assessInventory(model: String, tags: JsonElement?): Verdict {
        if (model.isBlank()) return Verdict.UNVERIFIED
        if (isCloudTagged(model)) return Verdict.CLOUD_TAGGED
        val models = (tags as? JsonObject)?.get("models") as? JsonArray ?: return Verdict.UNVERIFIED
        val name = canonicalName(model)
        val entry = models.firstOrNull { ((it as? JsonObject)?.get("name")).text() == name } as? JsonObject
            ?: return Verdict.NOT_INSTALLED
        // An integer as written: 5.0 and 5e0 are not one, as in the other two.
        val size = (entry["size"] as? JsonPrimitive)
            ?.takeIf { !it.isString && it.content.all { c -> c in '0'..'9' } }?.longOrNull
        return if (looksLocal(entry) && size != null && size > 0) Verdict.LOCAL else Verdict.NOT_LOCAL
    }

    fun assess(model: String, tags: JsonElement?, show: JsonElement?): Verdict {
        val listed = assessInventory(model, tags)
        if (listed != Verdict.LOCAL) return listed
        val record = show as? JsonObject ?: return Verdict.UNVERIFIED
        if (record["details"] !is JsonObject) return Verdict.UNVERIFIED
        return if (looksLocal(record) && !record["modelfile"].text().isNullOrEmpty()) Verdict.LOCAL else Verdict.NOT_LOCAL
    }

    private fun looksLocal(record: JsonObject): Boolean =
        (record["details"] as? JsonObject)?.get("format").text() == "gguf" &&
            record.none { (key, value) -> key.startsWith("remote") && !isEmpty(value) }

    private fun JsonElement?.text(): String? = (this as? JsonPrimitive)?.takeIf { it.isString }?.content

    /** null, false, 0, "", [] and {} say nothing; anything else in a `remote*` field does. */
    private fun isEmpty(value: JsonElement): Boolean = when (value) {
        is JsonNull -> true
        is JsonArray -> value.isEmpty()
        is JsonObject -> value.isEmpty()
        is JsonPrimitive ->
            if (value.isString) value.content.isEmpty()
            else value.booleanOrNull == false || value.doubleOrNull == 0.0
    }
}

/** One fixed, client-authored sentence per reason. Neither the model's name nor the daemon's text. */
internal object ModelNotLocalText {
    const val CLOUD =
        "Beskeden blev ikke sendt. Den valgte model kører i Ollama Cloud, ikke lokalt. Vælg en lokal model."
    const val UNPROVEN =
        "Beskeden blev ikke sendt, fordi det ikke kan bekræftes, at modellen kører lokalt. Vælg en anden model."

    fun of(verdict: LocalModelProof.Verdict): String =
        if (verdict == LocalModelProof.Verdict.CLOUD_TAGGED) CLOUD else UNPROVEN
}

/**
 * The local source would not have been local. Nothing was sent, and [ChatRouter] ends the
 * turn here: like a refusal by the rig (#2576), this is not a source that is down.
 */
internal class ModelNotLocalException(val verdict: LocalModelProof.Verdict) :
    RuntimeException(ModelNotLocalText.of(verdict))
