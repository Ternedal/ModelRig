package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

class AnswerSourceTest {
    private val flags = listOf(false, true)

    /** Every choice behind the line, one by one; a new row has to be written, not computed. */
    @Test
    fun theLineForEveryCombination() {
        val expected = mapOf(
            // mode, key, voice, fallback
            "rig ---" to AnswerSource.LOCAL,
            "rig --f" to AnswerSource.LOCAL,
            "rig -v-" to AnswerSource.LOCAL,
            "rig -vf" to AnswerSource.LOCAL,
            "rig k--" to AnswerSource.LOCAL,
            "rig k-f" to AnswerSource.CLOUD_FALLBACK,
            "rig kv-" to AnswerSource.CLOUD_VOICE,
            "rig kvf" to AnswerSource.CLOUD_VOICE_AND_FALLBACK,
            "cloud ---" to AnswerSource.CLOUD_WITHOUT_KEY,
            "cloud --f" to AnswerSource.CLOUD_WITHOUT_KEY,
            "cloud -v-" to AnswerSource.CLOUD_WITHOUT_KEY,
            "cloud -vf" to AnswerSource.CLOUD_WITHOUT_KEY,
            "cloud k--" to AnswerSource.CLOUD,
            "cloud k-f" to AnswerSource.CLOUD,
            "cloud kv-" to AnswerSource.CLOUD,
            "cloud kvf" to AnswerSource.CLOUD,
        )
        val actual = buildMap {
            for (mode in listOf("rig", "cloud")) for (key in flags) for (voice in flags) for (fallback in flags) {
                val name = "$mode " + (if (key) "k" else "-") + (if (voice) "v" else "-") + (if (fallback) "f" else "-")
                put(name, AnswerSource.text(mode, key, voice, fallback))
            }
        }
        assertEquals(expected, actual)
    }

    @Test
    fun cloudModeNeverMentionsTheRig() {
        for (key in flags) for (voice in flags) for (fallback in flags) {
            assertFalse("rig" in AnswerSource.text("cloud", key, voice, fallback))
        }
    }

    @Test
    fun eachCloudRouteInRigModeIsNamed() {
        assertEquals(AnswerSource.CLOUD_VOICE, AnswerSource.text("rig", true, true, false))
        assertEquals(AnswerSource.CLOUD_FALLBACK, AnswerSource.text("rig", true, false, true))
        assertEquals(AnswerSource.CLOUD_VOICE_AND_FALLBACK, AnswerSource.text("rig", true, true, true))
    }

    /**
     * The line and the turn agree for every route the router can choose (N2 on #2670): with
     * tools and documents on or off, a typed turn uses the cloud exactly when the line says so.
     */
    @Test
    fun theLineFollowsTheRouterOnEveryRoute() {
        for (mode in listOf("rig", "cloud")) for (tools in flags) for (rag in flags) for (key in flags) for (ragCloud in flags) {
            val plan = TurnRouter.plan(TurnInput(mode, tools, rag, key, ragCloud))
            val name = "$mode tools=$tools rag=$rag key=$key ragCloud=$ragCloud"
            // Refused in AppUi before anything is sent: "ingen cloud-nøgle".
            val refused = plan.useCloud && !key
            val expected = when {
                refused -> AnswerSource.CLOUD_WITHOUT_KEY
                plan.useCloud || plan.useRagCloud -> AnswerSource.CLOUD
                else -> AnswerSource.LOCAL
            }
            assertEquals(name, expected, AnswerSource.text(mode, key, voiceUsesCloud = false, autoCloudFallback = false))
            assertFalse("$name: tools without a key", refused && plan.useTools)
        }
    }

    /** The screen passes the user's live choices, not constants (a fixed "rig" is the old bug). */
    @Test
    fun theStartScreenPassesTheUsersOwnChoices() {
        val rel = "src/main/java/dk/ternedal/modelrig/ui/AppUi.kt"
        val src = listOf(java.io.File(rel), java.io.File("app/$rel")).first { it.isFile }.readText()
        val call = src.substringAfter("ChatEmptyState(").substringBefore("suggestions =").filterNot(Char::isWhitespace)
        assertEquals(
            "source=dk.ternedal.modelrig.logic.AnswerSource.text(mode=mode,hasCloudKey=store.cloudKey!=null," +
                "voiceUsesCloud=voiceUsesCloud,autoCloudFallback=autoFallback,),",
            call,
        )
        assertEquals(1, Regex("ChatEmptyState\\(").findAll(src).count())
    }
}
