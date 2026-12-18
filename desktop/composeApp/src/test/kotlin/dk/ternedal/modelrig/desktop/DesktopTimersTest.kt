package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.DesktopTimerAction
import kotlinx.coroutines.runBlocking
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** #2166 A on the desktop: set only when scheduled and saved; monotonic; a cancel is never undone. */
class DesktopTimersTest {
    private val id = "0123456789abcdef0123456789abcdef"
    private val other = "fedcba9876543210fedcba9876543210"

    private inner class FakeClock(var wall: Long = 1_000_000, var mono: Long = 50_000, override var epoch: String = "p1") :
        DesktopTimers.Clock {
        override fun wallMs() = wall
        override fun monoMs() = mono
    }

    private val clock = FakeClock()
    // Scheduled callbacks keyed by their monotonic due time (the executor is monotonic too).
    private val scheduled = mutableMapOf<Long, MutableList<() -> Unit>>()
    private var scheduleFails = false
    private val notified = mutableListOf<String>()

    private val notifier = object : DesktopTimers.Notifier {
        override val available = true
        override fun notify(title: String, text: String) { notified += "$title|$text" }
    }

    private fun timers(file: File?) =
        DesktopTimers(file, notifier, clock) { delay, run ->
            if (scheduleFails) throw java.util.concurrent.RejectedExecutionException("refused")
            val at = clock.mono + delay
            scheduled.getOrPut(at) { mutableListOf() }.add(run)
            DesktopTimers.Cancel { scheduled[at]?.remove(run) }
        }

    /** Monotonic time passes; [wallJump] moves the wall clock on top of that. */
    private fun advance(ms: Long, wallJump: Long = 0) {
        clock.mono += ms
        clock.wall += ms + wallJump
        scheduled.keys.filter { it <= clock.mono }.sorted().forEach { k -> scheduled.remove(k)?.toList()?.forEach { it() } }
    }

    private fun armedCount() = scheduled.values.sumOf { it.size }

    private fun restart() {
        scheduled.clear()
        clock.epoch = clock.epoch + "'"
        clock.mono = 7 // a new process: a new monotonic origin
    }

    private fun tmp(): File = Files.createTempDirectory("kaliv-timers").toFile().resolve("timers.json")

    @Test
    fun setSchedulesSavesAndRingsAtTheMonotonicTime() {
        val f = tmp()
        val t = timers(f)
        val out = t.set(DesktopTimerAction(id, 300, "pasta"))
        assertTrue(out is DesktopTimers.Outcome.Set && out.notifies)
        assertTrue(f.readText().contains(id))
        advance(299_999)
        assertTrue(t.ringing.value.isEmpty())
        advance(1)
        assertEquals(listOf(id), t.ringing.value.map { it.id })
        assertTrue(t.active.value.isEmpty())
        assertTrue(notified.single().contains("5 minutter") && notified.single().contains("pasta"))
        t.stop(id)
        assertTrue(t.ringing.value.isEmpty())
    }

    @Test
    fun wallClockJumpsNeverChangeTheCountdown() {
        val t = timers(tmp())
        t.set(DesktopTimerAction(id, 300, ""))
        advance(60_000, wallJump = 3_600_000)
        assertEquals(240_000, t.remainingMs(t.active.value.single()))
        advance(60_000, wallJump = -7_200_000)
        assertEquals(180_000, t.remainingMs(t.active.value.single()))
        assertTrue(t.ringing.value.isEmpty())
    }

    @Test
    fun aWallClockSetDaysForwardNeverLetsAUsedIdSetASecondTimer() {
        val t = timers(tmp())
        t.set(DesktopTimerAction(id, 60, ""))
        assertTrue(t.cancel(id))
        advance(1_000, wallJump = 10 * DesktopTimers.SEEN_HORIZON_MS)
        assertEquals(DesktopTimers.Outcome.Duplicate, t.set(DesktopTimerAction(id, 60, "")))
    }

    @Test
    fun replayIsADuplicateAfterCancelAfterFireAndAcrossARestart() {
        val f = tmp()
        val t = timers(f)
        t.set(DesktopTimerAction(id, 300, ""))
        t.set(DesktopTimerAction(other, 60, ""))
        assertTrue(t.cancel(id))
        advance(60_000)
        assertEquals(DesktopTimers.Outcome.Duplicate, t.set(DesktopTimerAction(id, 300, "")))
        assertEquals(DesktopTimers.Outcome.Duplicate, t.set(DesktopTimerAction(other, 60, "")))
        restart()
        assertEquals(DesktopTimers.Outcome.Duplicate, timers(f).set(DesktopTimerAction(id, 300, "")))
    }

    @Test
    fun aFailedSaveOnSetIsNotSetAndLeavesNothingScheduled() {
        val f = tmp()
        val t = timers(f)
        t.failSavesForTest = true
        assertEquals(DesktopTimers.Outcome.Failed("storage"), t.set(DesktopTimerAction(id, 60, "")))
        assertEquals(0, armedCount())
        assertTrue(t.active.value.isEmpty())
        assertFalse(f.exists())
        assertFalse(File(f.parentFile, "timers.json.tmp").exists())
        t.failSavesForTest = false
        assertTrue(t.set(DesktopTimerAction(id, 60, "")) is DesktopTimers.Outcome.Set, "the id is not burned")
    }

    @Test
    fun aSchedulingFailureSavesNothing() {
        val f = tmp()
        val t = timers(f)
        scheduleFails = true
        val out = t.set(DesktopTimerAction(id, 60, ""))
        assertTrue(out is DesktopTimers.Outcome.Failed)
        assertTrue(DesktopTimers.text(out, DesktopTimerAction(id, 60, "")).contains("IKKE sat"))
        assertFalse(f.exists(), "nothing was written")
        scheduleFails = false
        assertTrue(t.set(DesktopTimerAction(id, 60, "")) is DesktopTimers.Outcome.Set)
    }

    @Test
    fun aFailedSaveOnCancelKeepsItArmedAndARestartCannotResurrectACancel() {
        val f = tmp()
        val t = timers(f)
        t.set(DesktopTimerAction(id, 300, ""))
        t.failSavesForTest = true
        assertFalse(t.cancel(id))
        assertEquals(1, armedCount(), "still armed")
        assertEquals(listOf(id), t.active.value.map { it.id }, "still listed")
        t.failSavesForTest = false
        assertTrue(t.cancel(id))
        restart()
        val again = timers(f)
        assertTrue(again.active.value.isEmpty(), "a saved cancel stays cancelled after a restart")
        assertEquals(0, armedCount())
    }

    @Test
    fun aRestartReArmsAheadByWallTimeAndReportsMissedWithoutRinging() {
        val f = tmp()
        val first = timers(f)
        first.set(DesktopTimerAction(id, 600, ""))
        first.set(DesktopTimerAction(other, 60, ""))
        restart()
        clock.wall += 100_000
        val second = timers(f)
        assertEquals(listOf(id), second.active.value.map { it.id })
        assertEquals(500_000, second.remainingMs(second.active.value.single()))
        assertEquals(listOf(other), second.missed.value.map { it.id })
        assertTrue(second.ringing.value.isEmpty())
        advance(500_000)
        assertEquals(listOf(id), second.ringing.value.map { it.id })
        second.dismissMissed()
        assertTrue(second.missed.value.isEmpty())
        restart()
        assertTrue(timers(f).missed.value.isEmpty(), "a missed timer is reported once when its removal was saved")
    }

    @Test
    fun theOldestIdFromAnEarlierProcessIsStillADuplicateWhenTheGuardIsFull() {
        val f = tmp()
        val t = timers(f)
        for (i in 0 until DesktopTimers.MAX_SEEN - 1) {
            val aid = "%032x".format(i)
            assertTrue(t.set(DesktopTimerAction(aid, 60, "")) is DesktopTimers.Outcome.Set)
            assertTrue(t.cancel(aid))
        }
        restart()
        assertEquals(DesktopTimers.Outcome.Duplicate, timers(f).set(DesktopTimerAction("%032x".format(0), 60, "")))
    }

    @Test
    fun aTimerTheSchedulerRefusesAtStartIsKeptShownAndRetried() {
        val f = tmp()
        timers(f).set(DesktopTimerAction(id, 600, ""))
        restart()
        scheduleFails = true
        val refused = timers(f)
        assertTrue(refused.active.value.isEmpty())
        assertEquals(listOf(id), refused.unarmed.value.map { it.id }, "shown, not dropped")
        assertTrue(f.readText().contains(id), "still on disk")
        assertEquals(DesktopTimers.Outcome.Duplicate, refused.set(DesktopTimerAction(id, 600, "")))
        scheduleFails = false
        assertTrue(refused.set(DesktopTimerAction(other, 60, "")) is DesktopTimers.Outcome.Set)
        assertTrue(f.readText().contains(id), "a later save keeps the unarmed timer on disk")
        restart()
        val retried = timers(f)
        assertEquals(setOf(id, other), retried.active.value.map { it.id }.toSet(), "retried at the next start")
        assertTrue(retried.unarmed.value.isEmpty())
    }

    @Test
    fun anUnarmedTimerCanBeCancelledAndIsThenNotRetried() {
        val f = tmp()
        timers(f).set(DesktopTimerAction(id, 600, ""))
        restart()
        scheduleFails = true
        val refused = timers(f)
        refused.failSavesForTest = true
        assertFalse(refused.cancel(id), "an unsaved cancel is not reported as done")
        assertEquals(listOf(id), refused.unarmed.value.map { it.id }, "still listed")
        refused.failSavesForTest = false
        assertTrue(refused.cancel(id))
        assertTrue(refused.unarmed.value.isEmpty())
        assertFalse(f.readText().contains("\"id\":\"$id\",\"label\""), "gone from the stored timers")
        scheduleFails = false
        restart()
        assertTrue(timers(f).active.value.isEmpty(), "not retried at the next start")
    }

    @Test
    fun unarmedTimersCountAgainstTheLimit() {
        val f = tmp()
        val t0 = timers(f)
        repeat(DesktopTimers.MAX_ACTIVE) { assertTrue(t0.set(DesktopTimerAction("%032x".format(it), 600, "")) is DesktopTimers.Outcome.Set) }
        restart()
        scheduleFails = true
        val refused = timers(f)
        assertEquals(DesktopTimers.MAX_ACTIVE, refused.unarmed.value.size)
        scheduleFails = false
        assertEquals(DesktopTimers.Outcome.Failed("too_many_timers"), refused.set(DesktopTimerAction(id, 60, "")))
        assertTrue(refused.cancel("%032x".format(0)))
        assertTrue(refused.set(DesktopTimerAction(id, 60, "")) is DesktopTimers.Outcome.Set)
    }

    @Test
    fun unarmedTimersStayInTheCancellableListAfterTheDialogIsClosed() {
        // Review 6408252786: the one-time dialog was the only place to cancel an unarmed timer.
        // The list rows come from the timers alone, so closing the dialog cannot hide them.
        val f = tmp()
        val t0 = timers(f)
        repeat(DesktopTimers.MAX_ACTIVE) { assertTrue(t0.set(DesktopTimerAction("%032x".format(it), 600, "")) is DesktopTimers.Outcome.Set) }
        restart()
        scheduleFails = true
        val refused = timers(f)
        scheduleFails = false
        var rows = timerListRows(refused.active.value, refused.unarmed.value)
        assertEquals(DesktopTimers.MAX_ACTIVE, rows.size, "all 20 unarmed timers are listed")
        assertTrue(rows.all { it.unarmed })
        assertEquals(DesktopTimers.Outcome.Failed("too_many_timers"), refused.set(DesktopTimerAction(id, 60, "")))
        // Cancel one from the list, without a restart: it leaves the list and frees a place.
        assertTrue(refused.cancel(rows.first().timer.id))
        rows = timerListRows(refused.active.value, refused.unarmed.value)
        assertEquals(DesktopTimers.MAX_ACTIVE - 1, rows.size)
        assertTrue(refused.set(DesktopTimerAction(id, 60, "")) is DesktopTimers.Outcome.Set)
        rows = timerListRows(refused.active.value, refused.unarmed.value)
        assertEquals(id, rows.first().timer.id, "running timers first")
        assertFalse(rows.first().unarmed)
        assertEquals(DesktopTimers.MAX_ACTIVE, rows.size)
    }

    @Test
    fun theTimerListDoesNotDependOnTheUnarmedDialog() {
        // The overlay shows the list whenever timerListRows is non-empty; the dialog's
        // "seen" flag must not gate it (static read of the composable, no UI test harness here).
        val src = java.io.File("src/main/kotlin/dk/ternedal/modelrig/desktop/KalivTimerOverlay.kt").readText()
        val listStart = src.indexOf("val rows = timerListRows(active, unarmed)")
        val listEnd = src.indexOf("var unarmedSeen")
        assertTrue(listStart in 0 until listEnd, "the list is built before, and apart from, the dialog state")
        val list = src.substring(listStart, listEnd)
        assertTrue("if (rows.isNotEmpty())" in list)
        assertFalse("unarmedSeen" in list, "the list is not gated by the dialog")
        assertTrue("verticalScroll" in list, "20 rows scroll")
        // Review 6408546949: `rows.filterNot { it.unarmed }.forEach` passed the checks above. The list
        // renders every row it was given: exactly one loop, straight over rows, with nothing that
        // drops, filters or slices them on the way.
        assertEquals(1, Regex("""\.forEach\s*\{""").findAll(list).count { it.range.first > list.indexOf("Popup(") },
            "one loop inside the list")
        assertTrue(Regex("""\brows\.forEach\s*\{\s*row\s*->""").containsMatchIn(list), "the loop is rows.forEach { row ->")
        for (narrowing in listOf("filter", "take", "drop", "first(", "subList", "slice", "distinct", "rows.size", "?.let { rows")) {
            assertFalse(narrowing in list.substring(list.indexOf("Popup(")), "the list does not narrow its rows ($narrowing)")
        }
        assertTrue(Regex("""if \(row\.unarmed\)""").containsMatchIn(list), "an unarmed row is drawn, with its own label")
        assertTrue(Regex("""TextButton\(onClick = \{\s*cancelError = if \(timers\.cancel\(t\.id\)\)""").containsMatchIn(list),
            "every row cancels through DesktopTimers.cancel")
    }

    @Test
    fun fiveHundredPersistedIdsFromAnEarlierProcessAllStayDuplicates() {
        val f = tmp()
        f.parentFile.mkdirs()
        val ids = (0 until DesktopTimers.MAX_SEEN).map { "%032x".format(it) }
        val seenJson = ids.joinToString(",") { """{"id":"$it","atMonoMs":1,"epoch":"old"}""" }
        f.writeText("""{"active":[],"seen":[$seenJson]}""")
        val t = timers(f)
        assertEquals(DesktopTimers.Outcome.Duplicate, t.set(DesktopTimerAction(ids.first(), 60, "")), "the oldest")
        assertEquals(DesktopTimers.Outcome.Duplicate, t.set(DesktopTimerAction(ids.last(), 60, "")), "the newest")
        assertTrue(t.set(DesktopTimerAction(other, 60, "")) is DesktopTimers.Outcome.Set, "a new id still fits")
    }

    @Test
    fun corruptOrHostileFileIsIgnored() {
        val f = tmp()
        f.parentFile.mkdirs()
        f.writeText("""{"active":[{"id":"../x","label":"a","durationS":60,"fireAtWallMs":2000000,"fireAtMonoMs":0,"epoch":"x"}],"seen":[]}""")
        assertTrue(timers(f).active.value.isEmpty())
        f.writeText("not json")
        assertTrue(timers(f).active.value.isEmpty())
    }

    @Test
    fun theTimerLineBelongsToTheConversationThatProposedTheCard() = runBlocking {
        val shown = mutableListOf<String>()
        val saved = mutableListOf<Pair<Long, String>>()
        var current: Long? = 1L
        TimerConfirmLine.deliver("⏱ Timer sat", 1L, { current }, { shown += it }, { c, t -> saved += c to t })
        assertEquals(listOf("⏱ Timer sat"), shown)
        assertEquals(listOf(1L to "⏱ Timer sat"), saved)
        // The user switched conversation while the confirm was in flight.
        current = 2L
        TimerConfirmLine.deliver("⏱ Timer sat", 1L, { current }, { shown += it }, { c, t -> saved += c to t })
        assertEquals(1, shown.size, "never shown in another conversation")
        assertEquals(listOf(1L, 1L), saved.map { it.first }, "always saved to the proposing conversation")
    }

    @Test
    fun onlyASetTimerIsCalledSetAndTheDuplicateIsHonest() {
        val a = DesktopTimerAction(id, 3905, "æg")
        val timer = DesktopTimers.Timer(id, "æg", 3905, 0, 0, "p")
        val set = DesktopTimers.text(DesktopTimers.Outcome.Set(timer, notifies = true), a)
        assertTrue(set.contains("Timer sat") && set.contains("1 time 5 minutter 5 sekunder") && set.contains("kun, mens Kaliv er åben"))
        assertTrue(DesktopTimers.text(DesktopTimers.Outcome.Set(timer, notifies = false), a).contains("kun her i vinduet"))
        val dup = DesktopTimers.text(DesktopTimers.Outcome.Duplicate, a)
        assertTrue(dup.contains("allerede behandlet") && !dup.contains("allerede sat"))
        for (o in listOf(DesktopTimers.Outcome.Failed("storage"), DesktopTimers.Outcome.Failed("too_many_timers"),
                         DesktopTimers.Outcome.Failed("RejectedExecutionException"))) {
            val s = DesktopTimers.text(o, a)
            assertTrue(s.contains("IKKE sat") && !s.contains("Timer sat"), s)
        }
        assertEquals("4:59", remaining(298_500))
        assertEquals("0:00", remaining(-5))
        assertEquals("1:02:03", remaining(3_723_000))
    }
}
