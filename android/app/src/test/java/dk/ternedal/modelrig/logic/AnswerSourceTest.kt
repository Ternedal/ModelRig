package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AnswerSourceTest {
    private val flags = listOf(false, true)

    /** "Alt" only when no choice can send a turn to the cloud; checked over every combination. */
    @Test
    fun allOnTheRigIsSaidOnlyWhenNothingCanReachTheCloud() {
        for (mode in listOf("rig", "cloud")) for (key in flags) for (voice in flags) for (fallback in flags) {
            val text = AnswerSource.text(mode, key, voice, fallback)
            val canReachCloud = mode == "cloud" || (key && (voice || fallback))
            assertEquals("$mode key=$key voice=$voice fallback=$fallback", !canReachCloud, text == AnswerSource.LOCAL)
            assertEquals("$mode key=$key voice=$voice fallback=$fallback", canReachCloud, "Cloud" in text)
        }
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

    /** The line and the turn agree on when text goes to the cloud. */
    @Test
    fun theLineFollowsTheRouter() {
        for (mode in listOf("rig", "cloud")) {
            val cloud = TurnRouter.plan(TurnInput(mode, false, false, true, false)).useCloud
            assertEquals(cloud, AnswerSource.text(mode, true, false, false) == AnswerSource.CLOUD)
        }
        assertTrue(TurnRouter.plan(TurnInput("cloud", false, false, true, false)).useCloud)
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
