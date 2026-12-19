package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ControlCenterNexusCatalogClientTest {
    private val client = ControlCenterNexusCatalogClient("http://127.0.0.1:1", "unused")

    private val entry = """{"capability_id":"calendar.events.write","display_name":"Kalender: opret aftale",""" +
        """"description":"Opretter en aftale \u202e (bidi)","provider_id":"example-calendar","operation":"write",""" +
        """"approval":"explicit_user_confirmation","data_classification":"personal","external_transfer":true,""" +
        """"allowed_hosts":["calendar.example.invalid"],"manifest_sha256":"${"a".repeat(64)}",""" +
        """"reviewer":"anders","reviewed_at":"2026-12-19T16:00:00.000Z","active":false}"""

    private val imported = """{"schema":"kaliv-control-center-nexus-catalog/v1","state":"imported","reason":null,""" +
        """"execution":"none","signed":false,"source_id":"5da726bf-f16d-47df-8a00-a0fcfee05d29","generation":1,""" +
        """"generated_at":"2026-12-19T16:30:00Z","imported_at":"2026-12-19T17:00:00Z","age_seconds":90,""" +
        """"total":1,"capabilities":[$entry],"production_activation":false}"""

    private val empty = """{"schema":"kaliv-control-center-nexus-catalog/v1","state":"empty",""" +
        """"reason":"no_snapshot_imported","execution":"none","signed":false,"source_id":null,"generation":null,""" +
        """"generated_at":null,"imported_at":null,"age_seconds":null,"total":0,"capabilities":[],""" +
        """"production_activation":false}"""

    private fun mutate(base: String, change: (MutableMap<String, JsonElement>) -> Unit): String {
        val map = Json.parseToJsonElement(base).jsonObject.toMutableMap()
        change(map)
        return JsonObject(map).toString()
    }

    private fun mutateEntry(change: (MutableMap<String, JsonElement>) -> Unit): String = mutate(imported) { top ->
        val first = (top["capabilities"] as JsonArray)[0].jsonObject.toMutableMap()
        change(first)
        top["capabilities"] = JsonArray(listOf(JsonObject(first)))
    }

    private fun assertRejected(body: String) {
        val error = assertFailsWith<ControlCenterException> { client.parse(body) }
        assertTrue(error.message!!.contains("nexus catalog rejected"), error.message)
    }

    @Test
    fun parsesAnImportedCatalogAsInactiveDisplayData() {
        val catalog = client.parse(imported)
        assertEquals("imported", catalog.state)
        assertEquals(1L, catalog.generation)
        val first = catalog.entries.single()
        assertEquals("write", first.operation)
        assertEquals("anders", first.reviewer)
        assertFalse(first.description.contains('\u202e'), "bidi override must be removed")
    }

    @Test
    fun parsesAnEmptyCatalog() {
        val catalog = client.parse(empty)
        assertEquals("empty", catalog.state)
        assertTrue(catalog.entries.isEmpty())
        assertEquals("no_snapshot_imported", catalog.reason)
    }

    @Test
    fun rejectsContractBreaches() {
        val cases = mapOf<String, String>(
            "wrong schema" to mutate(imported) { it["schema"] = JsonPrimitive("kaliv-control-center-nexus-catalog/v2") },
            "execution" to mutate(imported) { it["execution"] = JsonPrimitive("allowed") },
            "signed" to mutate(imported) { it["signed"] = JsonPrimitive(true) },
            "activation" to mutate(imported) { it["production_activation"] = JsonPrimitive(true) },
            "unknown state" to mutate(imported) { it["state"] = JsonPrimitive("live") },
            "total mismatch" to mutate(imported) { it["total"] = JsonPrimitive(2) },
            "missing metadata" to mutate(imported) { it["generation"] = JsonNull },
            "generation zero" to mutate(imported) { it["generation"] = JsonPrimitive(0) },
            "negative age" to mutate(imported) { it["age_seconds"] = JsonPrimitive(-1) },
            "generated_at form" to mutate(imported) { it["generated_at"] = JsonPrimitive("2026-12-19 16:30") },
            "empty with entries" to mutate(empty) { top ->
                top["capabilities"] = Json.parseToJsonElement("[$entry]")
                top["total"] = JsonPrimitive(1)
            },
            "empty with metadata" to mutate(empty) { it["generation"] = JsonPrimitive(1) },
            "empty without reason" to mutate(empty) { it["reason"] = JsonNull },
            "unknown field" to mutate(imported) { it["tools"] = JsonArray(emptyList()) },
            "active entry" to mutateEntry { it["active"] = JsonPrimitive(true) },
            "secret_ref" to mutateEntry { it["secret_ref"] = JsonPrimitive("vault://x") },
            "operation" to mutateEntry { it["operation"] = JsonPrimitive("execute") },
            "write without confirmation" to mutateEntry { it["approval"] = JsonPrimitive("modelrig_policy") },
            "classification" to mutateEntry { it["data_classification"] = JsonPrimitive("secret") },
            "manifest hash" to mutateEntry { it["manifest_sha256"] = JsonPrimitive("A".repeat(64)) },
            "no hosts" to mutateEntry { it["allowed_hosts"] = JsonArray(emptyList()) },
            "blank id" to mutateEntry { it["capability_id"] = JsonPrimitive(" ") },
            "not json" to "{",
        )
        for ((name, body) in cases) {
            try {
                assertRejected(body)
            } catch (error: AssertionError) {
                throw AssertionError("case '$name' was not rejected", error)
            }
        }
    }

    @Test
    fun rejectsUnsortedOrDuplicateIds() {
        val second = entry.replace("calendar.events.write", "aaa.first.read").replace("\"write\"", "\"read\"")
        val unsorted = mutate(imported) { top ->
            top["capabilities"] = Json.parseToJsonElement("[$entry,$second]")
            top["total"] = JsonPrimitive(2)
        }
        assertRejected(unsorted)
        val duplicate = mutate(imported) { top ->
            top["capabilities"] = Json.parseToJsonElement("[$entry,$entry]")
            top["total"] = JsonPrimitive(2)
        }
        assertRejected(duplicate)
    }

    @Test
    fun plainTextRemovesControlAndFormatCharacters() {
        assertEquals("ab", nexusCatalogPlainText("a\u0007\u202eb"))
        assertEquals("ab", nexusCatalogPlainText("a\uDB40\uDC01b")) // U+E0001, a format character outside the BMP
        assertEquals("æøå", nexusCatalogPlainText("æøå"))
    }
}
