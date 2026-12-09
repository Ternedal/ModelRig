package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** #2166 A: only an exact `kaliv-client-action/timer/v1` reaches the desktop timer. */
class DesktopClientActionsTest {
    private val id = "0123456789abcdef0123456789abcdef"

    private fun one(extra: String = "", id: String = this.id, d: String = "300", label: String = "\"pasta\"",
                    schema: String = "\"${DesktopClientActions.TIMER_SCHEMA}\"", kind: String = "\"timer\"") =
        """{"schema":$schema,"kind":$kind,"action_id":"$id","duration_s":$d,"label":$label$extra}"""

    private fun parse(vararg items: String) =
        DesktopClientActions.parse(Json.parseToJsonElement("[" + items.joinToString(",") + "]"))

    @Test
    fun validActionIsKeptExactly() {
        assertEquals(listOf(DesktopTimerAction(id, 300, "pasta")), parse(one()))
        assertEquals(86_400, parse(one(d = "86400")).single().durationS)
        assertEquals("æg 🍝", parse(one(label = "\"æg 🍝\"")).single().label)
        assertTrue(DesktopClientActions.parse(null).isEmpty())
    }

    @Test
    fun anythingOffTheContractIsDropped() {
        val bad = listOf(
            one(extra = ",\"at\":\"03:00\""), one(id = "0123456789ABCDEF0123456789ABCDEF"), one(id = "abc"),
            one(d = "0"), one(d = "86401"), one(d = "-5"), one(d = "300.0"), one(d = "3e2"), one(d = "\"300\""),
            one(d = "true"), one(d = "null"), one(label = "5"), one(label = "\"a\\nb\""), one(label = "\" pasta\""), one(label = "\"pasta\\u202eatsap\""), one(label = "\"pa\\u200bsta\""),
            one(label = "\"" + "x".repeat(61) + "\""), one(schema = "\"other\""), one(kind = "\"alarm\""),
            """{"schema":"${DesktopClientActions.TIMER_SCHEMA}","kind":"timer","action_id":"$id","duration_s":300}""",
            "\"not an object\"",
        )
        for (b in bad) assertTrue(parse(b).isEmpty(), b)
    }

    @Test
    fun turnWithMalformedActionsStillDecodes() {
        val turn = Json { ignoreUnknownKeys = true }.decodeFromString(ToolTurn.serializer(),
            """{"status":"executed","answer":"ok","client_actions":[{"x":1},${one()}]}""")
        assertEquals("ok", turn.answer)
        assertEquals(listOf(id), turn.clientActions().map { it.actionId })
    }
}
