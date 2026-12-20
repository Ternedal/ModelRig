package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionStage
import java.util.concurrent.ExecutionException
import java.util.concurrent.Flow
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.time.Duration
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.time.format.ResolverStyle

/** One capability approved in KalivNexus. Display data only: never a tool. */
data class NexusCatalogEntry(
    val capabilityId: String,
    val displayName: String,
    val description: String,
    val providerId: String,
    val operation: String,
    val approval: String,
    val dataClassification: String,
    val externalTransfer: Boolean,
    val allowedHosts: List<String>,
    val manifestSha256: String,
    val reviewer: String,
    val reviewedAt: String,
)

data class NexusCatalog(
    val state: String,
    val reason: String?,
    val sourceId: String?,
    val generation: Long?,
    val generatedAt: String?,
    val importedAt: String?,
    val ageSeconds: Long?,
    val entries: List<NexusCatalogEntry>,
)

/**
 * Read-only desktop client for GET /api/v1/control-center/nexus-catalog (X-A05b2).
 *
 * The catalog lists what was approved in KalivNexus at export time. It is not
 * signed, nothing in it is active, and this client never turns an entry into an
 * action. It applies the backend's closed v1 contract again: duplicate keys and
 * JSON types other than the contract's are refused, and identifiers, times and
 * text follow the producer's rules (#2648 review P2.1, P2.2).
 */
class ControlCenterNexusCatalogClient(
    baseUrl: String,
    private val bearer: String,
    /** Whole exchange: connect, headers and body (X-A05c N17). */
    private val totalDeadline: Duration = Duration.ofSeconds(15),
) {
    companion object {
        const val SCHEMA = "kaliv-control-center-nexus-catalog/v1"
        private val TOP_KEYS = setOf(
            "schema", "state", "reason", "execution", "signed", "source_id", "generation",
            "generated_at", "imported_at", "age_seconds", "total", "capabilities", "production_activation",
        )
        private val ENTRY_KEYS = setOf(
            "capability_id", "display_name", "description", "provider_id", "operation", "approval",
            "data_classification", "external_transfer", "allowed_hosts", "manifest_sha256",
            "reviewer", "reviewed_at", "active",
        )
        private val STATES = setOf("imported", "empty", "unavailable")
        // Reasons per state, exactly as the worker produces them and the backend reduces them (#2648 N14).
        private val REASONS = mapOf(
            "empty" to setOf("no_snapshot_imported", "catalog_reset_or_empty"),
            "unavailable" to setOf("stored_snapshot_invalid", "stored_state_inconsistent", "store_error", "provider_error"),
        )
        // The desktop's own limits, the same as the backend's (#2648 N13).
        const val MAX_BODY_BYTES = 4 * 1024 * 1024
        const val MAX_ENTRIES = 500
        private val OPERATIONS = setOf("read", "write", "destructive")
        private val APPROVALS = setOf("modelrig_policy", "explicit_user_confirmation")
        private val CLASSIFICATIONS = setOf("public", "location", "personal", "sensitive")
        private val CAPABILITY_ID = Regex("^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)+$")
        private val PROVIDER_ID = Regex("^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
        private val HOST = Regex("^[a-z0-9-]+(?:\\.[a-z0-9-]+)+$")
        private val IPV4 = Regex("^[0-9]+(?:\\.[0-9]+){3}$")
        private val SHA256 = Regex("^[0-9a-f]{64}$")
        private val UUID = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        // Times (#2648 P2.2b): ASCII digits, years 0001-9999, real dates and times.
        private val UTC_SECONDS = Regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
        private val REVIEWED_AT = Regex("^([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\\.[0-9]{1,6})?Z$")
        private val INTEGER = Regex("^-?(?:0|[1-9][0-9]*)$")
        private val NON_PUBLIC_SUFFIXES = listOf(".localhost", ".internal", ".test", ".local")
        private val UTC_FORMAT = DateTimeFormatter.ofPattern("uuuu-MM-dd'T'HH:mm:ss'Z'").withResolverStyle(ResolverStyle.STRICT)
    }

    private val base = baseUrl.trimEnd('/')
    private val requestTimeout = Duration.ofSeconds(10)
    private val http = HttpClient.newBuilder()
        .connectTimeout(Duration.ofSeconds(5))
        .followRedirects(HttpClient.Redirect.NEVER)
        .build()

    /**
     * A 404 is the normal default-off state (the route is mounted only with the exact
     * opt-in KALIV_NEXUS_CATALOG_API=1) and is returned as null: absence, not an error.
     * Every other non-2xx answer stays an error.
     */
    fun catalog(): NexusCatalog? {
        val request = HttpRequest.newBuilder(URI.create(base + "/api/v1/control-center/nexus-catalog"))
            .header("Accept", "application/json")
            .header("Authorization", "Bearer $bearer")
            .timeout(requestTimeout)
            .GET()
            .build()
        // One deadline for the whole exchange, body included (X-A05c N17): the request
        // timeout alone stops at the headers. On expiry the exchange is cancelled, so no
        // thread or connection outlives the call. The body is collected by a bounded
        // subscriber: never more than MAX_BODY_BYTES in memory, and a non-2xx body is
        // never read at all.
        val exchange = http.sendAsync(request) { info ->
            if (info.statusCode() in 200..299) BoundedBodySubscriber(MAX_BODY_BYTES) else DiscardingBodySubscriber()
        }
        val response = try {
            exchange.get(totalDeadline.toMillis(), TimeUnit.MILLISECONDS)
        } catch (exc: TimeoutException) {
            exchange.cancel(true)
            throw ControlCenterException("Control Center nexus catalog failed: deadline exceeded")
        } catch (exc: ExecutionException) {
            val cause = exc.cause
            if (cause is BodyTooLargeException) fail("payload is too large")
            throw ControlCenterException("Control Center nexus catalog failed: ${(cause ?: exc)::class.simpleName}")
        } catch (exc: InterruptedException) {
            exchange.cancel(true)
            Thread.currentThread().interrupt()
            throw ControlCenterException("Control Center nexus catalog failed: interrupted")
        }
        if (response.statusCode() == 404) return null
        if (response.statusCode() !in 200..299) {
            throw ControlCenterException("Control Center nexus catalog failed (${response.statusCode()})")
        }
        return parseBytes(response.body() ?: fail("empty body"))
    }

    /**
     * Strict UTF-8 (X-A05c N15): the raw byte count is checked before decoding, and a
     * malformed or unmappable sequence is refused instead of being replaced with U+FFFD.
     */
    internal fun parseBytes(bytes: ByteArray): NexusCatalog {
        if (bytes.size > MAX_BODY_BYTES) fail("payload is too large")
        val text = try {
            Charsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
                .decode(ByteBuffer.wrap(bytes))
                .toString()
        } catch (exc: CharacterCodingException) {
            fail("payload is not valid UTF-8")
        }
        return parse(text)
    }

    internal fun parse(body: String): NexusCatalog {
        if (body.toByteArray(Charsets.UTF_8).size > MAX_BODY_BYTES) fail("payload is too large")
        if (!StrictJsonScanner(body).valid()) fail("invalid JSON, duplicate keys or nesting too deep")
        val parsed = try {
            Json.parseToJsonElement(body)
        } catch (exc: Exception) {
            fail("invalid payload: ${exc::class.simpleName}")
        }
        val top = exactObject(parsed, TOP_KEYS, "catalog")
        if (string(top, "schema") != SCHEMA) fail("unsupported schema")
        val state = string(top, "state")
        if (state !in STATES) fail("unsupported state")
        if (string(top, "execution") != "none") fail("execution must be none")
        if (bool(top, "signed")) fail("v0 catalogs are not signed")
        if (bool(top, "production_activation")) fail("production_activation must remain false")
        val total = long(top, "total")
        val reason = nullableString(top, "reason")
        val sourceId = nullableString(top, "source_id")
        val generation = nullableLong(top, "generation")
        val generatedAt = nullableString(top, "generated_at")
        val importedAt = nullableString(top, "imported_at")
        val ageSeconds = nullableLong(top, "age_seconds")
        val rawEntries = top["capabilities"] as? JsonArray ?: fail("capabilities must be a list")
        if (rawEntries.size > MAX_ENTRIES) fail("too many entries")
        if (total != rawEntries.size.toLong()) fail("total does not match the entries")

        if (state == "imported") {
            if (reason != null) fail("an imported catalog has no reason")
            if (sourceId == null || generation == null || generatedAt == null || importedAt == null || ageSeconds == null) {
                fail("imported catalog lacks source metadata")
            }
            if (!UUID.matches(sourceId)) fail("source_id has an invalid form")
            if (generation < 1) fail("generation must be >= 1")
            if (ageSeconds < 0) fail("age must be >= 0")
            if (!utcSeconds(generatedAt)) fail("generated_at has an invalid form")
            if (!utcSeconds(importedAt)) fail("imported_at has an invalid form")
        } else {
            val metadata = listOf(sourceId, generation, generatedAt, importedAt, ageSeconds)
            if (metadata.any { it != null } || rawEntries.isNotEmpty()) {
                fail("$state catalog must not carry entries or source metadata")
            }
            if (reason !in REASONS.getValue(state)) fail("$state catalog needs a known reason for that state")
        }

        val entries = rawEntries.map { parseEntry(it) }
        val ids = entries.map { it.capabilityId }
        if (ids != ids.sorted() || ids.size != ids.toSet().size) fail("capability ids must be unique and sorted")
        return NexusCatalog(state, reason, sourceId, generation, generatedAt, importedAt, ageSeconds, entries)
    }

    private fun parseEntry(element: JsonElement): NexusCatalogEntry {
        val entry = exactObject(element, ENTRY_KEYS, "catalog entry")
        if (bool(entry, "active")) fail("catalog entries are never active")
        val capabilityId = string(entry, "capability_id")
        if (capabilityId.length > 120 || !CAPABILITY_ID.matches(capabilityId)) fail("capability_id has an invalid form")
        val providerId = string(entry, "provider_id")
        if (providerId.length > 80 || !PROVIDER_ID.matches(providerId)) fail("provider_id has an invalid form")
        val operation = string(entry, "operation")
        val approval = string(entry, "approval")
        if (operation !in OPERATIONS) fail("unsupported operation")
        if (approval !in APPROVALS) fail("unsupported approval")
        if (operation != "read" && approval != "explicit_user_confirmation") {
            fail("write and destructive need explicit user confirmation")
        }
        val classification = string(entry, "data_classification")
        if (classification !in CLASSIFICATIONS) fail("unsupported data classification")
        val manifestSha256 = string(entry, "manifest_sha256")
        if (!SHA256.matches(manifestSha256)) fail("manifest_sha256 has an invalid form")
        val reviewedAt = string(entry, "reviewed_at")
        val reviewedSeconds = REVIEWED_AT.matchEntire(reviewedAt)?.groupValues?.get(1)
        if (reviewedSeconds == null || !utcSeconds(reviewedSeconds + "Z")) fail("reviewed_at is not a real UTC time")
        val rawHosts = entry["allowed_hosts"] as? JsonArray ?: fail("allowed_hosts must be a list")
        val hosts = rawHosts.map { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content ?: fail("host must be a string") }
        if (hosts.isEmpty() || hosts.size > 10 || hosts.size != hosts.toSet().size || !hosts.all { validHost(it) }) {
            fail("allowed_hosts is invalid")
        }
        val reviewer = text(entry, "reviewer", 100)
        return NexusCatalogEntry(
            capabilityId = capabilityId,
            displayName = text(entry, "display_name", 100),
            description = text(entry, "description", 1000),
            providerId = providerId,
            operation = operation,
            approval = approval,
            dataClassification = classification,
            externalTransfer = bool(entry, "external_transfer"),
            allowedHosts = hosts,
            manifestSha256 = manifestSha256,
            reviewer = reviewer,
            reviewedAt = reviewedAt,
        )
    }

    // --- typed field access: the JSON type must be exactly the contract's -------

    private fun exactObject(element: JsonElement, keys: Set<String>, what: String): JsonObject {
        val obj = element as? JsonObject ?: fail("$what must be an object")
        if (obj.keys != keys) fail("$what must have exactly the contract's fields")
        return obj
    }

    private fun primitive(obj: JsonObject, key: String): JsonPrimitive {
        val element = obj[key]
        if (element !is JsonPrimitive || element is JsonNull) fail("$key has the wrong JSON type")
        return element
    }

    private fun string(obj: JsonObject, key: String): String {
        val p = primitive(obj, key)
        if (!p.isString) fail("$key must be a JSON string")
        return p.content
    }

    private fun bool(obj: JsonObject, key: String): Boolean {
        val p = primitive(obj, key)
        if (p.isString) fail("$key must be a JSON boolean")
        return when (p.content) {
            "true" -> true
            "false" -> false
            else -> fail("$key must be a JSON boolean")
        }
    }

    private fun long(obj: JsonObject, key: String): Long {
        val p = primitive(obj, key)
        if (p.isString || !INTEGER.matches(p.content)) fail("$key must be a JSON integer")
        return p.content.toLongOrNull() ?: fail("$key is out of range")
    }

    private fun nullableString(obj: JsonObject, key: String): String? =
        if (obj[key] is JsonNull) null else string(obj, key)

    private fun nullableLong(obj: JsonObject, key: String): Long? =
        if (obj[key] is JsonNull) null else long(obj, key)

    /** Free text: the worker removed control and format characters, so any here means another producer. */
    private fun text(obj: JsonObject, key: String, limit: Int): String {
        val value = string(obj, key)
        if (!isNexusDisplayText(value, limit)) fail("$key is not valid display text")
        return value
    }

    private fun utcSeconds(value: String): Boolean = UTC_SECONDS.matches(value) && !value.startsWith("0000") && try {
        LocalDateTime.parse(value, UTC_FORMAT)
        true
    } catch (exc: DateTimeParseException) {
        false
    }

    private fun validHost(host: String): Boolean =
        host.length <= 253 && host != "localhost" && HOST.matches(host) && !IPV4.matches(host) &&
            NON_PUBLIC_SUFFIXES.none { host.endsWith(it) } &&
            host.split('.').none { it.startsWith("-") || it.endsWith("-") }

    private fun fail(message: String): Nothing =
        throw ControlCenterException("Control Center nexus catalog rejected: $message")
}

// SURROGATE (X-A05c N15): codePoints() joins valid pairs, so only an unpaired
// surrogate (possible through a JSON \\u escape) has this type, and it is refused.
private val HIDDEN_TYPES = setOf(
    Character.CONTROL, Character.FORMAT, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR, Character.SURROGATE,
)
private val SEPARATOR_TYPES = setOf(Character.SPACE_SEPARATOR, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR)

/**
 * The shared display-text rule (#2648 P2.2a), also in the worker and the backend:
 * at most [limit] code points, no control, format, line or paragraph separator
 * characters (outside the BMP too), no unpaired surrogate (X-A05c N15), and at
 * least one that is not a separator.
 */
internal fun isNexusDisplayText(value: String, limit: Int): Boolean {
    val types = value.codePoints().toArray().map { Character.getType(it).toByte() }
    return types.size <= limit && types.none { it in HIDDEN_TYPES } && types.any { it !in SEPARATOR_TYPES }
}

/**
 * Minimal RFC 8259 syntax check that also refuses a repeated key in any object.
 * kotlinx' parser keeps the last duplicate silently, so this runs first.
 */
internal class StrictJsonScanner(private val text: String, private val maxDepth: Int = 32) {
    private var i = 0
    private var depth = 0

    fun valid(): Boolean = try {
        skipWhitespace()
        value()
        skipWhitespace()
        i == text.length
    } catch (exc: IllegalStateException) {
        false
    }

    private fun value() {
        when (peek()) {
            '{' -> obj()
            '[' -> array()
            '"' -> string()
            't' -> literal("true")
            'f' -> literal("false")
            'n' -> literal("null")
            else -> number()
        }
    }

    private fun obj() {
        check(++depth <= maxDepth) { "nesting too deep" }
        i++
        val keys = HashSet<String>()
        skipWhitespace()
        if (peek() == '}') {
            i++
            depth--
            return
        }
        while (true) {
            skipWhitespace()
            check(peek() == '"')
            check(keys.add(string())) { "duplicate key" }
            skipWhitespace()
            check(peek() == ':')
            i++
            skipWhitespace()
            value()
            skipWhitespace()
            when (peek()) {
                ',' -> i++
                '}' -> {
                    i++
                    depth--
                    return
                }
                else -> error("expected , or }")
            }
        }
    }

    private fun array() {
        check(++depth <= maxDepth) { "nesting too deep" }
        i++
        skipWhitespace()
        if (peek() == ']') {
            i++
            depth--
            return
        }
        while (true) {
            skipWhitespace()
            value()
            skipWhitespace()
            when (peek()) {
                ',' -> i++
                ']' -> {
                    i++
                    depth--
                    return
                }
                else -> error("expected , or ]")
            }
        }
    }

    private fun string(): String {
        i++ // opening quote
        val out = StringBuilder()
        while (true) {
            check(i < text.length)
            val c = text[i++]
            when {
                c == '"' -> return out.toString()
                c == '\\' -> {
                    check(i < text.length)
                    when (val e = text[i++]) {
                        '"', '\\', '/' -> out.append(e)
                        'b' -> out.append('\b')
                        'f' -> out.append('\u000C')
                        'n' -> out.append('\n')
                        'r' -> out.append('\r')
                        't' -> out.append('\t')
                        'u' -> {
                            check(i + 4 <= text.length)
                            val code = text.substring(i, i + 4).toIntOrNull(16) ?: error("bad unicode escape")
                            out.append(code.toChar())
                            i += 4
                        }
                        else -> error("bad escape")
                    }
                }
                c < ' ' -> error("raw control character in string")
                else -> out.append(c)
            }
        }
    }

    private fun number() {
        val match = NUMBER.matchAt(text, i) ?: error("bad number")
        i = match.range.last + 1
    }

    private fun literal(word: String) {
        check(text.startsWith(word, i))
        i += word.length
    }

    private fun peek(): Char = if (i < text.length) text[i] else error("unexpected end")

    private fun skipWhitespace() {
        while (i < text.length && text[i] in " \t\n\r") i++
    }

    private companion object {
        val NUMBER = Regex("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
    }
}


internal class BodyTooLargeException : RuntimeException("body exceeds the limit")

/**
 * Collects at most [limit] bytes. The moment the body would exceed it, the
 * subscription is cancelled (the connection is released) and the result fails:
 * the limit plus one batch is the most that is ever buffered by this subscriber.
 */
internal class BoundedBodySubscriber(private val limit: Int) : HttpResponse.BodySubscriber<ByteArray?> {
    private val result = CompletableFuture<ByteArray?>()
    private val buffer = java.io.ByteArrayOutputStream()
    private var subscription: Flow.Subscription? = null
    private var size = 0L

    override fun getBody(): CompletionStage<ByteArray?> = result

    override fun onSubscribe(subscription: Flow.Subscription) {
        this.subscription = subscription
        subscription.request(1)
    }

    override fun onNext(item: List<ByteBuffer>) {
        if (result.isDone) return
        val incoming = item.sumOf { it.remaining().toLong() }
        if (size + incoming > limit) {
            subscription?.cancel()
            result.completeExceptionally(BodyTooLargeException())
            return
        }
        for (chunk in item) {
            val bytes = ByteArray(chunk.remaining())
            chunk.get(bytes)
            buffer.write(bytes)
        }
        size += incoming
        subscription?.request(1)
    }

    override fun onError(throwable: Throwable) {
        result.completeExceptionally(throwable)
    }

    override fun onComplete() {
        result.complete(buffer.toByteArray())
    }
}

/** A non-2xx answer: the body is never read; the subscription is cancelled at once. */
internal class DiscardingBodySubscriber : HttpResponse.BodySubscriber<ByteArray?> {
    private val result = CompletableFuture<ByteArray?>()

    override fun getBody(): CompletionStage<ByteArray?> = result

    override fun onSubscribe(subscription: Flow.Subscription) {
        subscription.cancel()
        result.complete(null)
    }

    override fun onNext(item: List<ByteBuffer>) = Unit

    override fun onError(throwable: Throwable) {
        result.complete(null)
    }

    override fun onComplete() {
        result.complete(null)
    }
}
