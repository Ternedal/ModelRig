package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration

@Serializable
private data class NexusCatalogEntryWire(
    @SerialName("capability_id") val capabilityId: String,
    @SerialName("display_name") val displayName: String,
    val description: String,
    @SerialName("provider_id") val providerId: String,
    val operation: String,
    val approval: String,
    @SerialName("data_classification") val dataClassification: String,
    @SerialName("external_transfer") val externalTransfer: Boolean,
    @SerialName("allowed_hosts") val allowedHosts: List<String>,
    @SerialName("manifest_sha256") val manifestSha256: String,
    val reviewer: String,
    @SerialName("reviewed_at") val reviewedAt: String,
    val active: Boolean,
)

@Serializable
private data class NexusCatalogWire(
    val schema: String,
    val state: String,
    val reason: String?,
    val execution: String,
    val signed: Boolean,
    @SerialName("source_id") val sourceId: String?,
    val generation: Long?,
    @SerialName("generated_at") val generatedAt: String?,
    @SerialName("imported_at") val importedAt: String?,
    @SerialName("age_seconds") val ageSeconds: Long?,
    val total: Int,
    val capabilities: List<NexusCatalogEntryWire>,
    @SerialName("production_activation") val productionActivation: Boolean,
)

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
 * action: a payload that claims otherwise is refused, not shown.
 */
class ControlCenterNexusCatalogClient(baseUrl: String, private val bearer: String) {
    companion object {
        const val SCHEMA = "kaliv-control-center-nexus-catalog/v1"
        private val STATES = setOf("imported", "empty", "unavailable")
        private val OPERATIONS = setOf("read", "write", "destructive")
        private val APPROVALS = setOf("modelrig_policy", "explicit_user_confirmation")
        private val CLASSIFICATIONS = setOf("public", "location", "personal", "sensitive")
        private val SHA256 = Regex("^[0-9a-f]{64}$")
        private val UTC_SECONDS = Regex("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z$")
    }

    private val base = baseUrl.trimEnd('/')
    private val json = Json { ignoreUnknownKeys = false; explicitNulls = true }
    private val http = HttpClient.newBuilder()
        .connectTimeout(Duration.ofSeconds(5))
        .build()

    fun catalog(): NexusCatalog {
        val request = HttpRequest.newBuilder(URI.create(base + "/api/v1/control-center/nexus-catalog"))
            .header("Accept", "application/json")
            .header("Authorization", "Bearer $bearer")
            .timeout(Duration.ofSeconds(10))
            .GET()
            .build()
        val response = try {
            http.send(request, HttpResponse.BodyHandlers.ofString())
        } catch (exc: Exception) {
            throw ControlCenterException("Control Center nexus catalog failed: ${exc::class.simpleName}")
        }
        if (response.statusCode() !in 200..299) {
            throw ControlCenterException("Control Center nexus catalog failed (${response.statusCode()})")
        }
        return parse(response.body())
    }

    internal fun parse(body: String): NexusCatalog {
        val wire = try {
            json.decodeFromString<NexusCatalogWire>(body)
        } catch (exc: Exception) {
            fail("invalid payload: ${exc::class.simpleName}")
        }
        if (wire.schema != SCHEMA) fail("unsupported schema")
        if (wire.execution != "none") fail("execution must be none")
        if (wire.signed) fail("v0 catalogs are not signed")
        if (wire.productionActivation) fail("production_activation must remain false")
        if (wire.state !in STATES) fail("unsupported state")
        if (wire.total != wire.capabilities.size) fail("total does not match the entries")

        val imported = wire.state == "imported"
        val metadata = listOf(wire.sourceId, wire.generation, wire.generatedAt, wire.importedAt, wire.ageSeconds)
        if (imported && metadata.any { it == null }) fail("imported catalog lacks source metadata")
        if (!imported && (metadata.any { it != null } || wire.capabilities.isNotEmpty())) {
            fail("${wire.state} catalog must not carry entries or source metadata")
        }
        if (!imported && wire.reason.isNullOrBlank()) fail("${wire.state} catalog needs a reason")
        if (imported) {
            if (wire.generation!! < 1) fail("generation must be >= 1")
            if (wire.ageSeconds!! < 0) fail("age must be >= 0")
            if (!UTC_SECONDS.matches(wire.generatedAt!!)) fail("generated_at has an invalid form")
        }

        val entries = wire.capabilities.map { parseEntry(it) }
        val ids = entries.map { it.capabilityId }
        if (ids != ids.sorted() || ids.size != ids.toSet().size) fail("capability ids must be unique and sorted")
        return NexusCatalog(
            state = wire.state,
            reason = wire.reason?.trim()?.takeIf { it.isNotEmpty() },
            sourceId = wire.sourceId,
            generation = wire.generation,
            generatedAt = wire.generatedAt,
            importedAt = wire.importedAt,
            ageSeconds = wire.ageSeconds,
            entries = entries,
        )
    }

    private fun parseEntry(wire: NexusCatalogEntryWire): NexusCatalogEntry {
        if (wire.active) fail("catalog entries are never active")
        if (wire.capabilityId.isBlank()) fail("capability_id is blank")
        if (wire.operation !in OPERATIONS) fail("unsupported operation")
        if (wire.approval !in APPROVALS) fail("unsupported approval")
        if (wire.operation != "read" && wire.approval != "explicit_user_confirmation") {
            fail("write and destructive need explicit user confirmation")
        }
        if (wire.dataClassification !in CLASSIFICATIONS) fail("unsupported data classification")
        if (!SHA256.matches(wire.manifestSha256)) fail("manifest_sha256 has an invalid form")
        if (wire.allowedHosts.isEmpty()) fail("allowed_hosts is empty")
        return NexusCatalogEntry(
            capabilityId = wire.capabilityId,
            displayName = nexusCatalogPlainText(wire.displayName),
            description = nexusCatalogPlainText(wire.description),
            providerId = wire.providerId,
            operation = wire.operation,
            approval = wire.approval,
            dataClassification = wire.dataClassification,
            externalTransfer = wire.externalTransfer,
            allowedHosts = wire.allowedHosts.map { nexusCatalogPlainText(it) },
            manifestSha256 = wire.manifestSha256,
            reviewer = nexusCatalogPlainText(wire.reviewer),
            reviewedAt = nexusCatalogPlainText(wire.reviewedAt),
        )
    }

    private fun fail(message: String): Nothing =
        throw ControlCenterException("Control Center nexus catalog rejected: $message")
}

/**
 * Text from a manifest is untrusted. Control and format characters (including
 * bidi overrides) are removed again on the client, whatever the worker did.
 */
internal fun nexusCatalogPlainText(value: String): String {
    val out = StringBuilder(value.length)
    value.codePoints().forEach { codePoint ->
        val type = Character.getType(codePoint).toByte()
        if (type != Character.CONTROL && type != Character.FORMAT) out.appendCodePoint(codePoint)
    }
    return out.toString()
}
