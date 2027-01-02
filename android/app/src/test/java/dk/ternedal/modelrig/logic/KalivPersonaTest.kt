package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.net.cloudTurnMessages
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** U4: the default may say "Anders' egen maskine" to the rig, and to nobody else. */
class KalivPersonaTest {
    private val claims = listOf("Anders' egen maskine", "lokal assistent", "riggens status")

    @Test
    fun theDefaultMakesItsClaimsOnTheRig() {
        // The text as it was before it moved here: a changed letter changes what the rig's model is told.
        val sha = java.security.MessageDigest.getInstance("SHA-256").digest(KalivPersona.DEFAULT.toByteArray())
        assertEquals("d4d0cc233ea98e2015f60107cf5c69aed6c0d89d7ee252396d75ce49bc6c623a", sha.joinToString("") { "%02x".format(it) })
        assertEquals(KalivPersona.DEFAULT, TokenStore.DEFAULT_SYSTEM)
        for (claim in claims) assertTrue(claim, claim in KalivPersona.DEFAULT)
    }

    @Test
    fun aCloudModelIsToldWhereItRunsAndIsStillKaliv() {
        val cloud = KalivPersona.forCloud(KalivPersona.DEFAULT)
        for (claim in claims) assertFalse(claim, claim in cloud)
        assertTrue(cloud.startsWith(KalivPersona.CLOUD_IDENTITY))
        for (kept in listOf("Du er Kaliv", "INGEN emojis", "Svar KORT", "Find ikke på")) assertTrue(kept, kept in cloud)
        assertEquals("run twice", cloud, KalivPersona.forCloud(cloud))
    }

    @Test
    fun theUsersOwnWordsAreLeftAsTheyAre() {
        val own = "Svar som en pirat på min lokal assistent-maskine."
        assertEquals(KalivPersona.CLOUD_IDENTITY + "\n\n" + own, KalivPersona.forCloud("  $own\n"))
        assertEquals(KalivPersona.CLOUD_IDENTITY, KalivPersona.forCloud(" "))
    }

    /** P2.2 on #2792: Settings trims, and somebody may paste the line that is put in front. */
    @Test
    fun theClaimsDoNotSurviveAtTheEndOfTheTextOrBehindTheLine() {
        val first = KalivPersona.DEFAULT.substringBefore(" Du taler dansk")
        assertTrue(first, first.endsWith("Anders' egen maskine."))
        assertEquals(KalivPersona.CLOUD_IDENTITY + "\n\nDu er Kaliv, en personlig AI-assistent.", KalivPersona.forCloud(first))
        val line = KalivPersona.CLOUD_IDENTITY
        val cloud = KalivPersona.forCloud(KalivPersona.DEFAULT)
        for (before in listOf(line, "$line\n\n", "$line $line\n")) assertEquals(before, cloud, KalivPersona.forCloud(before + KalivPersona.DEFAULT))
        assertEquals("further down: moved to the top", "$line\n\nVær sjov.\n\nOg kort.", KalivPersona.forCloud("Vær sjov.\n$line\nOg kort."))
        val android = "- Du er en lokal assistent med værktøjer (bl.a. læse riggens status og tilføje noter) når de er slået til. " +
            "Kald et værktøj når det giver mening — beskriv det ikke bare, og pral ikke med evner du ikke bruger."
        for (copied in listOf(android, android.substringBefore(" — ") + ".")) {
            assertEquals("$line\n\n- Brug kun værktøjer, hvis den aktuelle kørselsvej eksplicit stiller dem til rådighed.", KalivPersona.forCloud(copied))
        }
        assertEquals("in the middle of the user's own", "$line\n\nHej. Du er Kaliv, en personlig AI-assistent. Vær sjov.",
            KalivPersona.forCloud("Hej. $first Vær sjov."))
    }

    /** Every direct call to the cloud goes through here: chat, retry and the fallback with the rig's instructions. */
    @Test
    fun aDirectCloudCallCarriesTheCloudsVersion() {
        val sent = cloudTurnMessages(listOf("system" to KalivPersona.DEFAULT, "user" to "a", "assistant" to "b", "user" to "c"))
        assertEquals(listOf("system" to KalivPersona.forCloud(KalivPersona.DEFAULT), "user" to "c"), sent)
    }

    /** The two tool routes (send and retry) go to the cloud through the rig, and say so themselves. */
    @Test
    fun theToolRoutesAndTheSpokenTurnPickByRoute() {
        val rel = "src/main/java/dk/ternedal/modelrig/ui/AppUi.kt"
        val src = listOf(File(rel), File("app/$rel")).first { it.isFile }.readText()
        assertEquals(2, Regex("""system = if \(viaCloud\) dk\.ternedal\.modelrig\.logic\.KalivPersona\.forCloud\(sys\) else sys,""").findAll(src).count())
        // A document question is only planned for the rig, so it carries the rig's text (U4-P2a).
        assertEquals("no other way", 2, Regex("""system = sys\b""").findAll(src).count())
        assertEquals(2, Regex("""ragChatStream\(t, rigModel, srcFilter, system = sys,""").findAll(src).count())
        assertEquals(1, Regex("""system = voiceSystemAtStart,""").findAll(src).count())
        assertEquals(1, Regex("""val voiceSystemAtStart = if \(voiceKeyAtStart == null\) store\.rigSystem\.trim\(\) else null""").findAll(src).count())
    }

    /** What is written for the rig alone stays there when the cloud steps in, as on the desktop (ChatRouter). */
    @Test
    fun theCloudIsGivenTheCloudsInstructionsAlsoWhenItStepsInForTheRig() {
        val rel = "src/main/java/dk/ternedal/modelrig/ui/AppUi.kt"
        val src = listOf(File(rel), File("app/$rel")).first { it.isFile }.readText()
        assertEquals("send and retry, each chosen and stepping in", 4, Regex("""CloudClient\(key\)\.chatStream\(cModel, cloudHistory,""").findAll(src).count())
        assertEquals("and no other way", 4, Regex("""CloudClient\([^)]*\)\s*\.chatStream""").findAll(src).count())
        // What they hold is tried against a rig that is gone in TurnMessagesTest.
        assertEquals(2, Regex("""val cloudHistory = turnMessages\.cloud\n""").findAll(src).count())
        assertEquals(2, Regex("""val history = turnMessages\.chosen\n""").findAll(src).count())
        assertEquals(2, Regex("""TurnMessages\.of\(store, useCloud, convo\)""").findAll(src).count())
    }

    /** The desktop has the same rule in its own copy; the lines it tells a cloud model are the same. */
    @Test
    fun theDesktopTellsTheCloudTheSame() {
        val rel = "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/net/ChatRouter.kt"
        val src = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, rel) }.first { it.isFile }.readText()
        for (line in KalivPersona.CLOUD_IDENTITY.split(". ").map { it.trimEnd('.') }) assertTrue(line, line in src)
    }
}
