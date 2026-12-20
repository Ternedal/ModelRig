package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import java.io.File
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertNotNull
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ControlCenterNexusCatalogClientTest {
    private val client = ControlCenterNexusCatalogClient("http://127.0.0.1:1", "unused")

    // The worker's real projection of the KalivNexus fixture, shared with the worker
    // and Go tests (#2648 review N9).
    private val projection: String = listOf(
        "../../tests/fixtures/nexus_catalog_projection_v1.json",
        "../tests/fixtures/nexus_catalog_projection_v1.json",
    ).map { File(it) }.first { it.isFile }.readText()

    // A worker-produced projection with cleaned text and review times without and
    // with six fraction digits (#2648 review P2.2a).
    private val edgeProjection: String = listOf(
        "../../tests/fixtures/nexus_catalog_projection_v1_edge.json",
        "../tests/fixtures/nexus_catalog_projection_v1_edge.json",
    ).map { File(it) }.first { it.isFile }.readText()

    private fun mutate(change: (MutableMap<String, JsonElement>) -> Unit): String {
        val map = Json.parseToJsonElement(projection).jsonObject.toMutableMap()
        change(map)
        return JsonObject(map).toString()
    }

    private fun mutateEntry(index: Int, change: (MutableMap<String, JsonElement>) -> Unit): String = mutate { top ->
        val entries = top.getValue("capabilities").jsonArray.toMutableList()
        val entry = entries[index].jsonObject.toMutableMap()
        change(entry)
        entries[index] = JsonObject(entry)
        top["capabilities"] = JsonArray(entries)
    }

    private fun empty(reason: JsonElement, state: String = "empty"): String = mutate { top ->
        top["state"] = JsonPrimitive(state)
        top["reason"] = reason
        listOf("source_id", "generation", "generated_at", "imported_at", "age_seconds").forEach { top[it] = JsonNull }
        top["capabilities"] = JsonArray(emptyList())
        top["total"] = JsonPrimitive(0)
    }

    private fun assertRejected(name: String, body: String) {
        assertTrue(body != projection, "case '$name' did not change the projection")
        val error = try {
            client.parse(body)
            null
        } catch (exc: ControlCenterException) {
            exc
        }
        assertTrue(error != null && error.message!!.contains("nexus catalog rejected"), "case '$name' was not rejected")
    }

    @Test
    fun parsesTheWorkersProjection() {
        val catalog = client.parse(projection)
        assertEquals("imported", catalog.state)
        assertEquals(1L, catalog.generation)
        assertEquals(listOf("calendar.events.write", "weather.current.read"), catalog.entries.map { it.capabilityId })
        assertEquals("write", catalog.entries[0].operation)
        assertEquals("anders", catalog.entries[0].reviewer)
    }

    @Test
    fun parsesEveryWorkerProducedProjection() {
        val edge = client.parse(edgeProjection)
        assertEquals(" Kalender  opret ", edge.entries[0].displayName)
        assertEquals("2026-12-19T16:28:33Z", edge.entries[0].reviewedAt)
        assertEquals("2026-12-19T16:28:33.123456Z", edge.entries[1].reviewedAt)
    }

    @Test
    fun acceptsReasonsOnlyForTheirOwnState() {
        assertEquals("no_snapshot_imported", client.parse(empty(JsonPrimitive("no_snapshot_imported"))).reason)
        assertEquals("catalog_reset_or_empty", client.parse(empty(JsonPrimitive("catalog_reset_or_empty"))).reason)
        assertEquals("provider_error", client.parse(empty(JsonPrimitive("provider_error"), "unavailable")).reason)
        assertEquals("store_error", client.parse(empty(JsonPrimitive("store_error"), "unavailable")).reason)
        assertRejected("unavailable reason on empty", empty(JsonPrimitive("provider_error")))
        assertRejected("empty reason on unavailable", empty(JsonPrimitive("no_snapshot_imported"), "unavailable"))
    }

    @Test
    fun rejectsImpossibleReviewTimes() {
        for (value in listOf("2026-99-99T99:99:99Z", "2026-02-30T10:00:00.000Z", "ordinary text", "2026-12-19T16:28:33.1234567Z")) {
            assertRejected("reviewed_at $value", mutateEntry(1) { it["reviewed_at"] = JsonPrimitive(value) })
        }
    }

    // N13: the desktop's own limits.
    @Test
    fun enforcesItsOwnSizeEntryAndDepthLimits() {
        val padded = projection + " ".repeat(ControlCenterNexusCatalogClient.MAX_BODY_BYTES - projection.toByteArray().size)
        assertEquals(2, client.parse(padded).entries.size)
        assertRejected("one byte over", "$padded ")
        val template = Json.parseToJsonElement(projection).jsonObject.getValue("capabilities").jsonArray[1].jsonObject
        val many = (0..ControlCenterNexusCatalogClient.MAX_ENTRIES).map { n ->
            JsonObject(template.toMutableMap().also { it["capability_id"] = JsonPrimitive("cap.x%04d".format(n)) })
        }
        assertRejected("501 entries", mutate { top ->
            top["capabilities"] = JsonArray(many)
            top["total"] = JsonPrimitive(many.size)
        })
        assertTrue(StrictJsonScanner("[".repeat(32) + "]".repeat(32)).valid())
        assertFalse(StrictJsonScanner("[".repeat(33) + "]".repeat(33)).valid())
        assertFalse(StrictJsonScanner("{\"a\":".repeat(40) + "1" + "}".repeat(40)).valid())
    }

    @Test
    fun keepsLargeGenerationsExact() {
        for (generation in listOf("9007199254740993", "9223372036854775807")) {
            val body = projection.replace("\"generation\": 1,", "\"generation\": $generation,")
            assertEquals(generation.toLong(), client.parse(body).generation)
        }
    }

    // P2.1: duplicate keys in either order, and JSON types other than the contract's.
    @Test
    fun rejectsAmbiguousOrMistypedFields() {
        val cases = mapOf(
            "active true then false" to projection.replaceFirst("\"active\": false", "\"active\": true, \"active\": false"),
            "active false then true" to projection.replaceFirst("\"active\": false", "\"active\": false, \"active\": true"),
            "signed twice" to projection.replaceFirst("\"signed\": false", "\"signed\": true, \"signed\": false"),
            "signed as string" to projection.replaceFirst("\"signed\": false", "\"signed\": \"false\""),
            "active as string" to projection.replaceFirst("\"active\": false", "\"active\": \"false\""),
            "active as null" to projection.replaceFirst("\"active\": false", "\"active\": null"),
            "transfer as string" to projection.replaceFirst("\"external_transfer\": true", "\"external_transfer\": \"true\""),
            "generation as string" to projection.replaceFirst("\"generation\": 1,", "\"generation\": \"1\","),
            "generation as float" to projection.replaceFirst("\"generation\": 1,", "\"generation\": 1.0,"),
            "generation overflow" to projection.replaceFirst("\"generation\": 1,", "\"generation\": 9223372036854775808,"),
            "total as string" to projection.replaceFirst("\"total\": 2", "\"total\": \"2\""),
            "trailing data" to "$projection{}",
            "not json" to "{",
        )
        cases.forEach { (name, body) -> assertRejected(name, body) }
    }

    @Test
    fun rejectsContractBreaches() {
        val cases = mapOf(
            "wrong schema" to mutate { it["schema"] = JsonPrimitive("kaliv-control-center-nexus-catalog/v2") },
            "execution" to mutate { it["execution"] = JsonPrimitive("allowed") },
            "signed" to mutate { it["signed"] = JsonPrimitive(true) },
            "activation" to mutate { it["production_activation"] = JsonPrimitive(true) },
            "unknown state" to mutate { it["state"] = JsonPrimitive("live") },
            "total mismatch" to mutate { it["total"] = JsonPrimitive(3) },
            "missing metadata" to mutate { it["generation"] = JsonNull },
            "generation zero" to mutate { it["generation"] = JsonPrimitive(0) },
            "negative age" to mutate { it["age_seconds"] = JsonPrimitive(-1) },
            "imported with reason" to mutate { it["reason"] = JsonPrimitive("no_snapshot_imported") },
            "unknown field" to mutate { it["tools"] = JsonArray(emptyList()) },
            "secret_ref top level" to mutate { it["secret_ref"] = JsonPrimitive("vault://x") },
            "empty with entries" to mutate { top ->
                top["state"] = JsonPrimitive("empty")
                top["reason"] = JsonPrimitive("no_snapshot_imported")
            },
            "empty with an unsafe reason" to empty(JsonPrimitive("provider_error:RuntimeError")),
            "empty without reason" to empty(JsonNull),
            "later entry active" to mutateEntry(1) { it["active"] = JsonPrimitive(true) },
            "later entry secret_ref" to mutateEntry(1) { it["secret_ref"] = JsonPrimitive("vault://x") },
            "later entry missing field" to mutateEntry(1) { it.remove("reviewer") },
            "operation" to mutateEntry(1) { it["operation"] = JsonPrimitive("execute") },
            "write without confirmation" to mutateEntry(0) { it["approval"] = JsonPrimitive("modelrig_policy") },
            "classification" to mutateEntry(1) { it["data_classification"] = JsonPrimitive("secret") },
            "manifest hash" to mutateEntry(1) { it["manifest_sha256"] = JsonPrimitive("A".repeat(64)) },
            "no hosts" to mutateEntry(1) { it["allowed_hosts"] = JsonArray(emptyList()) },
            "localhost host" to mutateEntry(1) { it["allowed_hosts"] = JsonArray(listOf(JsonPrimitive("localhost"))) },
            "unsorted ids" to mutate { top ->
                top["capabilities"] = JsonArray(top.getValue("capabilities").jsonArray.reversed())
            },
        )
        cases.forEach { (name, body) -> assertRejected(name, body) }
    }

    // P2.2 / N10: every displayed field, field by field, in a later entry too.
    @Test
    fun rejectsControlAndFormatCharactersInEveryDisplayedField() {
        val cases = mapOf(
            "bidi in capability_id" to mutateEntry(1) { it["capability_id"] = JsonPrimitive("weather.current\u202e.read") },
            "tag in provider_id" to mutateEntry(1) { it["provider_id"] = JsonPrimitive("example-weather\uDB40\uDC01") },
            "tab in imported_at" to mutate { it["imported_at"] = JsonPrimitive("2026-12-19T17:00:00Z\t") },
            "offset generated_at" to mutate { it["generated_at"] = JsonPrimitive("2026-12-19T16:30:00+00:00") },
            "invalid date" to mutate { it["imported_at"] = JsonPrimitive("2026-02-30T10:00:00Z") },
            "uppercase source_id" to mutate { it["source_id"] = JsonPrimitive(it.getValue("source_id").toString().trim('"').uppercase()) },
            "bidi in reviewer" to mutateEntry(1) { it["reviewer"] = JsonPrimitive("anders\u202e") },
            "tag in reviewer" to mutateEntry(1) { it["reviewer"] = JsonPrimitive("anders\uDB40\uDC01") },
            "bell in display_name" to mutateEntry(1) { it["display_name"] = JsonPrimitive("Vejr\u0007") },
            "bidi in description" to mutateEntry(0) { it["description"] = JsonPrimitive("Opretter \u202e aftale") },
            "newline in reviewed_at" to mutateEntry(1) { it["reviewed_at"] = JsonPrimitive("2026-12-19T16:28:33.711Z\n") },
            "bidi in host" to mutateEntry(1) { it["allowed_hosts"] = JsonArray(listOf(JsonPrimitive("api\u202e.example.invalid"))) },
        )
        cases.forEach { (name, body) -> assertRejected(name, body) }
    }

    // #2648 P2.2a round 3: one display-text rule in all three layers.
    @Test
    fun displayTextRuleMatchesTheWorkerAndBackend() {
        assertFalse(isNexusDisplayText("a\u0007b", 100))
        assertFalse(isNexusDisplayText("a\u202eb", 100))
        assertFalse(isNexusDisplayText("a\uDB40\uDC01b", 100)) // U+E0001, a format character outside the BMP
        assertFalse(isNexusDisplayText("anders\u2028x", 100))
        assertFalse(isNexusDisplayText("\u00a0\u2003 ", 100))
        assertFalse(isNexusDisplayText("", 100))
        assertFalse(isNexusDisplayText(" ".repeat(100) + "x", 100))
        assertFalse(isNexusDisplayText("\uD835\uDD38".repeat(101), 100))
        assertTrue(isNexusDisplayText("\uD835\uDD38".repeat(100), 100)) // 100 code points, 200 chars
        assertTrue(isNexusDisplayText("x" + " ".repeat(99), 100))
        assertTrue(isNexusDisplayText("\u00a0anders\u00a0", 100))
        assertTrue(isNexusDisplayText("æøå Kalender: opret aftale", 100))
        assertRejected("reviewer 100 spaces then x", mutateEntry(1) { it["reviewer"] = JsonPrimitive(" ".repeat(100) + "x") })
        assertRejected("description with paragraph separator", mutateEntry(1) { it["description"] = JsonPrimitive("Vejr\u2029nu") })
    }

    // #2648 P2.2b: ASCII digits, years 0001-9999, real dates and times.
    @Test
    fun timesUseAsciiDigitsAndRealDates() {
        for (value in listOf("2026-12-19T16:28:33.\u0661Z", "\uff12\uff10\uff12\uff16-12-19T16:28:33Z", "0000-01-01T00:00:00.000Z", "2026-12-19T16:28:60Z")) {
            assertRejected("reviewed_at $value", mutateEntry(1) { it["reviewed_at"] = JsonPrimitive(value) })
        }
        for (key in listOf("imported_at", "generated_at")) {
            for (value in listOf("0000-12-19T16:30:00Z", "\uff12\uff10\uff12\uff16-12-19T16:30:00Z")) {
                assertRejected("$key $value", mutate { it[key] = JsonPrimitive(value) })
            }
        }
        for (value in listOf("0001-01-01T00:00:00Z", "9999-12-31T23:59:59.999999Z", "2028-02-29T12:00:00.5Z")) {
            assertEquals(value, client.parse(mutateEntry(1) { it["reviewed_at"] = JsonPrimitive(value) }).entries[1].reviewedAt)
        }
    }

    // #2648 P2.2c: a large valid catalog passes; the backend sends it unescaped.
    @Test
    fun acceptsANearLimitCatalog() {
        val template = Json.parseToJsonElement(projection).jsonObject.getValue("capabilities").jsonArray[1].jsonObject
        val label = "a".repeat(63)
        val entries = (0 until 500).map { n ->
            JsonObject(template.toMutableMap().also {
                it["capability_id"] = JsonPrimitive("cap.x%04d".format(n))
                it["display_name"] = JsonPrimitive("\uD835\uDD38".repeat(100))
                it["description"] = JsonPrimitive("<&>".repeat(333) + "\uD835\uDD38")
                it["reviewer"] = JsonPrimitive("\uD835\uDD38".repeat(100))
                it["allowed_hosts"] = JsonArray((0 until 10).map { i -> JsonPrimitive("$label.$label.$label.h%03d.example.com".format(i)) })
            })
        }
        val body = mutate { top ->
            top["capabilities"] = JsonArray(entries)
            top["total"] = JsonPrimitive(entries.size)
        }
        assertTrue(body.toByteArray().size in (2 * 1024 * 1024)..ControlCenterNexusCatalogClient.MAX_BODY_BYTES)
        assertEquals(500, client.parse(body).entries.size)
    }

    @Test
    fun strictScannerRefusesDuplicatesAtAnyDepth() {
        assertTrue(StrictJsonScanner("""{"a":{"b":1,"c":[{"d":true}]}}""").valid())
        assertFalse(StrictJsonScanner("""{"a":1,"a":1}""").valid())
        assertFalse(StrictJsonScanner("""{"a":{"b":1,"b":2}}""").valid())
        assertFalse(StrictJsonScanner("""[{"x":1,"x":1}]""").valid())
        assertFalse(StrictJsonScanner("""{"a":1}x""").valid())
        assertTrue(StrictJsonScanner("""{"a":"\u0041","A":1}""").valid())
        assertFalse(StrictJsonScanner("""{"A":1,"\u0041":2}""").valid()) // same key once unescaped
    }

    // N10: the transport sends the Bearer token to the right path and never follows a redirect.
    @Test
    fun sendsTheBearerTokenAndRefusesRedirects() {
        val seen = mutableListOf<String>()
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/api/v1/control-center/nexus-catalog") { exchange ->
            seen += "${exchange.requestMethod} ${exchange.requestURI} ${exchange.requestHeaders.getFirst("Authorization")}"
            val bytes = projection.toByteArray()
            exchange.sendResponseHeaders(200, bytes.size.toLong())
            exchange.responseBody.use { it.write(bytes) }
        }
        server.createContext("/redirect/api/v1/control-center/nexus-catalog") { exchange ->
            exchange.responseHeaders.add("Location", "/api/v1/control-center/nexus-catalog")
            exchange.sendResponseHeaders(302, -1)
            exchange.close()
        }
        val hugeFullyWritten = java.util.concurrent.atomic.AtomicBoolean(false)
        server.createContext("/huge/api/v1/control-center/nexus-catalog") { exchange ->
            // 64 MiB streamed without a length: a client that stops at its limit closes
            // the connection long before the server gets to write it all (#2648 N13).
            exchange.sendResponseHeaders(200, 0)
            try {
                exchange.responseBody.use { out ->
                    val chunk = ByteArray(64 * 1024) { ' '.code.toByte() }
                    repeat(1024) { out.write(chunk) }
                }
                hugeFullyWritten.set(true)
            } catch (exc: java.io.IOException) {
                // The client stopped reading; expected.
            }
        }
        server.createContext("/off/api/v1/control-center/nexus-catalog") { exchange ->
            // Default-off: the backend never mounted the route.
            exchange.sendResponseHeaders(404, -1)
            exchange.close()
        }
        server.createContext("/broken/api/v1/control-center/nexus-catalog") { exchange ->
            exchange.sendResponseHeaders(500, -1)
            exchange.close()
        }
        server.start()
        try {
            val base = "http://127.0.0.1:${server.address.port}"
            val catalog = assertNotNull(ControlCenterNexusCatalogClient(base, "secret-token").catalog())
            assertEquals(2, catalog.entries.size)
            // 404 is the default-off state: absence (null), never an error and never a catalog.
            assertNull(ControlCenterNexusCatalogClient("$base/off", "secret-token").catalog())
            // Every other non-2xx stays an error; only 404 means absent.
            val broken = assertFailsWith<ControlCenterException> {
                ControlCenterNexusCatalogClient("$base/broken", "secret-token").catalog()
            }
            assertTrue(broken.message!!.contains("(500)"), broken.message)
            assertEquals(listOf("GET /api/v1/control-center/nexus-catalog Bearer secret-token"), seen)
            val error = assertFailsWith<ControlCenterException> {
                ControlCenterNexusCatalogClient("$base/redirect", "secret-token").catalog()
            }
            assertTrue(error.message!!.contains("(302)"), error.message)
            assertEquals(1, seen.size, "the redirect target must not be contacted")
            val tooLarge = assertFailsWith<ControlCenterException> {
                ControlCenterNexusCatalogClient("$base/huge", "secret-token").catalog()
            }
            assertTrue(tooLarge.message!!.contains("too large"), tooLarge.message)
            Thread.sleep(500)
            assertFalse(hugeFullyWritten.get(), "the client read the whole response instead of stopping at its limit")
        } finally {
            server.stop(0)
        }
    }
}
