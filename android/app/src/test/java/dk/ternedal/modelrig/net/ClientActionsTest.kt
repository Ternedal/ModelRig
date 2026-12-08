package dk.ternedal.modelrig.net

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** #2166 A: only an exact `kaliv-client-action/timer/v1` reaches the phone's alarm. */
class ClientActionsTest {
    private val id = "0123456789abcdef0123456789abcdef"

    private fun one(extra: String = "", id: String = this.id, d: String = "300", label: String = "\"pasta\"",
                    schema: String = "\"${ClientActionContract.TIMER_SCHEMA}\"", kind: String = "\"timer\"") =
        """{"schema":$schema,"kind":$kind,"action_id":"$id","duration_s":$d,"label":$label$extra}"""

    private fun parse(vararg items: String) = ClientActionContract.parse(JSONArray("[" + items.joinToString(",") + "]"))

    @Test
    fun `a valid action is kept exactly`() {
        assertEquals(listOf(TimerAction(id, 300, "pasta")), parse(one()))
        assertEquals(listOf(TimerAction(id, 1, "")), parse(one(d = "1", label = "\"\"")))
        assertEquals(86_400, parse(one(d = "86400")).single().durationS)
        assertEquals("æg 🍝", parse(one(label = "\"æg 🍝\"")).single().label)
    }

    @Test
    fun `absent field on an older rig is empty`() {
        assertTrue(ClientActionContract.parse(null).isEmpty())
    }

    @Test
    fun `anything off the contract is dropped, never guessed`() {
        val bad = listOf(
            one(extra = ",\"at\":\"03:00\""), one(id = "0123456789ABCDEF0123456789ABCDEF"), one(id = "abc"),
            one(d = "0"), one(d = "86401"), one(d = "-5"), one(d = "300.5"), one(d = "\"300\""), one(d = "true"),
            one(d = "9999999999999"), one(label = "5"), one(label = "\"a\\nb\""), one(label = "\" pasta\""), one(label = "\"pasta\\u202eatsap\""), one(label = "\"pa\\u200bsta\""),
            one(label = "\"" + "x".repeat(61) + "\""), one(schema = "\"other\""), one(kind = "\"alarm\""),
            """{"schema":"${ClientActionContract.TIMER_SCHEMA}","kind":"timer","action_id":"$id","duration_s":300}""",
            "\"not an object\"",
        )
        for (b in bad) assertTrue(b, parse(b).isEmpty())
    }

    @Test
    fun `duplicate ids keep the first and the list is capped`() {
        val other = "fedcba9876543210fedcba9876543210"
        assertEquals(listOf(300, 60), parse(one(), one(d = "120"), one(id = other, d = "60")).map { it.durationS })
        val many = (0 until 20).map { i -> one(id = "%032x".format(i)) }
        assertEquals(ClientActionContract.MAX_ACTIONS, parse(*many.toTypedArray()).size)
    }
}
