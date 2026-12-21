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

    // X-A05c N15: strict UTF-8 and no unpaired surrogate in any displayed text.
    @Test
    fun refusesInvalidUtf8AndUnpairedSurrogates() {
        val good = projection.toByteArray(Charsets.UTF_8)
        assertEquals(2, client.parseBytes(good).entries.size)
        val invalidSequences = listOf(
            byteArrayOf(0xC3.toByte()), // truncated two-byte sequence
            byteArrayOf(0xC0.toByte(), 0xAF.toByte()), // overlong "/"
            byteArrayOf(0xED.toByte(), 0xA0.toByte(), 0x80.toByte()), // UTF-8-encoded surrogate U+D800
            byteArrayOf(0xF4.toByte(), 0x90.toByte(), 0x80.toByte(), 0x80.toByte()), // above U+10FFFF
            byteArrayOf(0xFF.toByte()),
        )
        val marker = "\"anders\"".toByteArray(Charsets.UTF_8)
        val at = (0..good.size - marker.size).first { i -> marker.indices.all { good[i + it] == marker[it] } }
        for (bad in invalidSequences) {
            val body = good.copyOfRange(0, at) + bad + good.copyOfRange(at, good.size)
            val error = assertFailsWith<ControlCenterException> { client.parseBytes(body) }
            assertTrue(error.message!!.contains("not valid UTF-8"), error.message)
        }
        // A lone surrogate can still arrive through a JSON escape; the display rule refuses it.
        assertFalse(isNexusDisplayText("a\uD800b", 100))
        assertFalse(isNexusDisplayText("a\uDC00", 100))
        assertTrue(isNexusDisplayText("a\uD83D\uDE00b", 100)) // a valid pair is one code point
        assertRejected("description with escaped lone surrogate", mutateEntry(1) { it["description"] = JsonPrimitive("Vejr\uD800nu") })
        // The raw byte count is checked before decoding.
        val tooLarge = ByteArray(ControlCenterNexusCatalogClient.MAX_BODY_BYTES + 1) { ' '.code.toByte() }
        val error = assertFailsWith<ControlCenterException> { client.parseBytes(tooLarge) }
        assertTrue(error.message!!.contains("too large"), error.message)
    }

    // X-A05c N17: one deadline for the whole exchange, the body included.
    @Test
    fun enforcesADeadlineOnTheBody() {
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.executor = java.util.concurrent.Executors.newCachedThreadPool()
        val release = java.util.concurrent.CountDownLatch(1)
        server.createContext("/slow/api/v1/control-center/nexus-catalog") { exchange ->
            // Headers and the first bytes at once, then the body stalls.
            val bytes = projection.toByteArray()
            exchange.sendResponseHeaders(200, bytes.size.toLong())
            exchange.responseBody.write(bytes, 0, 64)
            exchange.responseBody.flush()
            release.await(30, java.util.concurrent.TimeUnit.SECONDS)
            exchange.close()
        }
        server.createContext("/off/api/v1/control-center/nexus-catalog") { exchange ->
            // Default-off answered with a body that never ends: 404 must not wait for it.
            exchange.sendResponseHeaders(404, 0)
            exchange.responseBody.write("x".toByteArray())
            exchange.responseBody.flush()
            release.await(30, java.util.concurrent.TimeUnit.SECONDS)
            exchange.close()
        }
        server.createContext("/trickle/api/v1/control-center/nexus-catalog") { exchange ->
            // Every byte arrives well within any per-read timeout, but the whole body never
            // finishes inside the deadline: only an end-to-end deadline stops this.
            val bytes = projection.toByteArray()
            exchange.sendResponseHeaders(200, bytes.size.toLong())
            try {
                for (b in bytes) {
                    exchange.responseBody.write(b.toInt())
                    exchange.responseBody.flush()
                    if (release.await(50, java.util.concurrent.TimeUnit.MILLISECONDS)) break
                }
            } catch (_: java.io.IOException) {
                // The client cancelled the exchange.
            }
            exchange.close()
        }
        server.start()
        try {
            val base = "http://127.0.0.1:${server.address.port}"
            val deadline = java.time.Duration.ofMillis(1500)
            for (path in listOf("/slow", "/trickle")) {
                val started = System.nanoTime()
                val error = assertFailsWith<ControlCenterException> {
                    ControlCenterNexusCatalogClient("$base$path", "secret-token", deadline).catalog()
                }
                val elapsedMs = (System.nanoTime() - started) / 1_000_000
                assertTrue(error.message!!.contains("deadline exceeded"), "$path: ${error.message}")
                assertTrue(elapsedMs < 5_000, "$path: deadline not enforced, took $elapsedMs ms")
            }
            val started = System.nanoTime()
            assertNull(ControlCenterNexusCatalogClient("$base/off", "secret-token", deadline).catalog())
            val elapsedMs = (System.nanoTime() - started) / 1_000_000
            assertTrue(elapsedMs < 1_000, "404 waited for its body: $elapsedMs ms")
        } finally {
            release.countDown()
            server.stop(0)
        }
    }

    // X-A05c N17: an I/O failure while the body is read is an error, never a catalog.
    @Test
    fun reportsABodyCutShortAsAnError() {
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/api/v1/control-center/nexus-catalog") { exchange ->
            val bytes = projection.toByteArray()
            exchange.sendResponseHeaders(200, bytes.size.toLong())
            exchange.responseBody.write(bytes, 0, bytes.size / 2)
            exchange.responseBody.flush()
            // Drop the connection mid-body.
            exchange.httpContext.server.stop(0)
        }
        server.start()
        val base = "http://127.0.0.1:${server.address.port}"
        assertFailsWith<ControlCenterException> {
            ControlCenterNexusCatalogClient(base, "secret-token", java.time.Duration.ofSeconds(5)).catalog()
        }
    }

    /**
     * A bare HTTP/1.1 server for one exchange: full control over what reaches the wire
     * and when, and it sees the client's side of the connection close.
     */
    private fun rawServer(handle: (java.net.Socket) -> Unit): Pair<java.net.ServerSocket, Thread> {
        val listener = java.net.ServerSocket(0, 1, java.net.InetAddress.getByName("127.0.0.1"))
        val thread = Thread {
            try {
                listener.accept().use { socket ->
                    val input = socket.getInputStream()
                    // Consume the request head.
                    var last = 0
                    var run = 0
                    while (run < 4) {
                        val b = input.read()
                        if (b < 0) return@use
                        run = if ((b == '\r'.code || b == '\n'.code) && b != last) run + 1 else if (b == '\r'.code || b == '\n'.code) 1 else 0
                        last = b
                    }
                    handle(socket)
                }
            } catch (_: java.io.IOException) {
                // listener closed
            }
        }
        thread.isDaemon = true
        thread.start()
        return listener to thread
    }

    private fun head(length: Int) =
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: $length\r\n\r\n".toByteArray()

    // X-A05c review P2.1: on the deadline the exchange is cancelled and the connection is
    // actually released, not just the caller unblocked. The server keeps trickling a byte
    // every 20 ms and records when the client's side is gone.
    @Test
    fun releasesTheConnectionWhenTheDeadlineExpires() {
        val bytes = projection.toByteArray()
        val closedAt = java.util.concurrent.atomic.AtomicLong(0)
        val (listener, thread) = rawServer { socket ->
            val out = socket.getOutputStream()
            out.write(head(bytes.size))
            out.flush()
            try {
                for (b in bytes) {
                    out.write(b.toInt())
                    out.flush()
                    Thread.sleep(20)
                }
            } catch (_: java.io.IOException) {
                closedAt.set(System.nanoTime())
            }
        }
        try {
            val base = "http://127.0.0.1:${listener.localPort}"
            val started = System.nanoTime()
            val error = assertFailsWith<ControlCenterException> {
                ControlCenterNexusCatalogClient(base, "secret-token", java.time.Duration.ofMillis(1000)).catalog()
            }
            assertTrue(error.message!!.contains("deadline exceeded"), error.message)
            thread.join(4_000)
            val released = closedAt.get()
            assertTrue(released != 0L, "the connection was still open 4 s after the deadline")
            val afterStartMs = (released - started) / 1_000_000
            assertTrue(afterStartMs < 3_000, "connection released only after $afterStartMs ms")
        } finally {
            listener.close()
        }
    }

    // X-A05c review P2.1: complete, valid JSON followed by an early end of the body (less
    // than the announced Content-Length) is an error. Only the transport says the body
    // is incomplete here; the bytes received would parse.
    @Test
    fun refusesValidJsonWhenTheBodyEndsBeforeItsLength() {
        val bytes = projection.toByteArray()
        assertEquals(2, client.parseBytes(bytes).entries.size) // what arrives is a valid catalog
        val (listener, thread) = rawServer { socket ->
            val out = socket.getOutputStream()
            out.write(head(bytes.size + 100))
            out.write(bytes)
            out.flush()
            // Close without the last 100 announced bytes.
        }
        try {
            val base = "http://127.0.0.1:${listener.localPort}"
            assertFailsWith<ControlCenterException> {
                ControlCenterNexusCatalogClient(base, "secret-token", java.time.Duration.ofSeconds(5)).catalog()
            }
            thread.join(2_000)
        } finally {
            listener.close()
        }
    }

    // X-A05c N19: the desktop's end of the worker -> Go -> desktop chain. The bytes the
    // backend sends (pinned by the Go test) parse, and every displayed text is exactly
    // what the worker produced (pinned by the worker test).
    @Test
    fun parsesTheBackendsNearLimitOutputOfTheWorkersProjection() {
        fun gz(name: String): ByteArray = listOf("../../tests/fixtures/$name", "../tests/fixtures/$name")
            .map { File(it) }.first { it.isFile }
            .let { java.util.zip.GZIPInputStream(it.inputStream()).use { input -> input.readBytes() } }
        val backend = gz("nexus_catalog_backend_v1_near_limit.json.gz")
        val worker = Json.parseToJsonElement(String(gz("nexus_catalog_projection_v1_near_limit.json.gz"), Charsets.UTF_8))
        assertTrue(backend.size > 3 * 1024 * 1024, "only ${backend.size} bytes")
        assertTrue(backend.size <= ControlCenterNexusCatalogClient.MAX_BODY_BYTES)
        val catalog = client.parseBytes(backend)
        val expected = worker.jsonObject["capabilities"]!!.jsonArray
        assertEquals(500, catalog.entries.size)
        assertEquals(expected.size, catalog.entries.size)
        for ((entry, raw) in catalog.entries.zip(expected)) {
            val e = raw.jsonObject
            fun text(key: String) = (e[key] as JsonPrimitive).content
            assertEquals(text("capability_id"), entry.capabilityId)
            assertEquals(text("display_name"), entry.displayName)
            assertEquals(text("description"), entry.description)
            assertEquals(text("reviewer"), entry.reviewer)
            assertEquals(e["allowed_hosts"]!!.jsonArray.map { (it as JsonPrimitive).content }, entry.allowedHosts)
        }
        assertTrue(catalog.entries.first().displayName.codePointAt(0) > 0xFFFF, "multibyte text expected")
    }
}

