package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.DesktopTimerAction
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** #2166 A on the desktop: set only when armed and saved; rings in Kaliv; survives a restart honestly. */
class DesktopTimersTest {
    private val id = "0123456789abcdef0123456789abcdef"
    private val other = "fedcba9876543210fedcba9876543210"
    private var clock = 1_000_000L
    private val scheduled = mutableMapOf<Long, MutableList<() -> Unit>>()
    private val notified = mutableListOf<String>()

    private val notifier = object : DesktopTimers.Notifier {
        override val available = true
        override fun notify(title: String, text: String) { notified += "$title|$text" }
    }

    private fun timers(file: File?, n: DesktopTimers.Notifier = notifier) =
        DesktopTimers(file, n, now = { clock }) { delay, run ->
            val at = clock + delay
            scheduled.getOrPut(at) { mutableListOf() }.add(run)
            DesktopTimers.Cancel { scheduled[at]?.remove(run) }
        }

    private fun advanceTo(t: Long) {
        clock = t
        scheduled.keys.filter { it <= t }.sorted().forEach { k -> scheduled.remove(k)?.toList()?.forEach { it() } }
    }

    private fun tmp(): File = Files.createTempDirectory("kaliv-timers").toFile().resolve("timers.json")

    @Test
    fun setArmsSavesAndRingsAtTheTime() {
        val f = tmp()
        val t = timers(f)
        val out = t.set(DesktopTimerAction(id, 300, "pasta"))
        assertTrue(out is DesktopTimers.Outcome.Set && out.notifies)
        assertTrue(f.readText().contains(id))
        assertEquals(listOf(id), t.active.value.map { it.id })
        advanceTo(1_299_999)
        assertTrue(t.ringing.value.isEmpty())
        advanceTo(1_300_000)
        assertEquals(listOf(id), t.ringing.value.map { it.id })
        assertTrue(t.active.value.isEmpty())
        assertEquals(1, notified.size)
        assertTrue(notified.single().contains("5 minutter") && notified.single().contains("pasta"))
        t.stop(id)
        assertTrue(t.ringing.value.isEmpty())
    }

    @Test
    fun replayedActionSetsNothingNewEvenAfterRestart() {
        val f = tmp()
        timers(f).set(DesktopTimerAction(id, 300, ""))
        assertEquals(DesktopTimers.Outcome.Duplicate, timers(f).set(DesktopTimerAction(id, 300, "")))
    }

    @Test
    fun replayHorizonIsExplicit() {
        val f = tmp()
        timers(f).set(DesktopTimerAction(id, 60, ""))
        clock += DesktopTimers.SEEN_HORIZON_MS - 1
        assertEquals(DesktopTimers.Outcome.Duplicate, timers(f).set(DesktopTimerAction(id, 60, "")), "inside the horizon")
        clock += 2
        assertTrue(timers(f).set(DesktopTimerAction(id, 60, "")) is DesktopTimers.Outcome.Set, "after it, a new timer")
    }

    @Test
    fun cancelRemovesItAndItNeverRings() {
        val t = timers(tmp())
        t.set(DesktopTimerAction(id, 60, ""))
        assertTrue(t.cancel(id))
        assertFalse(t.cancel(id))
        advanceTo(2_000_000)
        assertTrue(t.ringing.value.isEmpty())
        assertTrue(notified.isEmpty())
    }

    @Test
    fun restartReArmsAheadAndReportsMissedWithoutRinging() {
        val f = tmp()
        val first = timers(f)
        first.set(DesktopTimerAction(id, 600, ""))
        first.set(DesktopTimerAction(other, 60, ""))
        scheduled.clear() // the process ended
        clock = 1_100_000
        val second = timers(f)
        assertEquals(listOf(id), second.active.value.map { it.id })
        assertEquals(listOf(other), second.missed.value.map { it.id })
        assertTrue(second.ringing.value.isEmpty())
        advanceTo(1_600_000)
        assertEquals(listOf(id), second.ringing.value.map { it.id })
        second.dismissMissed()
        assertTrue(second.missed.value.isEmpty())
    }

    @Test
    fun unsavableIsNotSet() {
        val dir = Files.createTempDirectory("kaliv-timers-ro").toFile()
        val f = dir.resolve("timers.json")
        f.mkdirs() // a directory where the file should be: the save fails
        val t = timers(f)
        val out = t.set(DesktopTimerAction(id, 60, ""))
        assertTrue(out is DesktopTimers.Outcome.Failed)
        assertTrue(t.active.value.isEmpty())
        assertTrue(scheduled.isEmpty())
        assertTrue(DesktopTimers.text(out, DesktopTimerAction(id, 60, "")).contains("IKKE sat"))
    }

    @Test
    fun corruptOrHostileFileIsIgnored() {
        val f = tmp()
        f.parentFile.mkdirs()
        f.writeText("""{"active":[{"id":"../x","label":"a","durationS":60,"fireAtMs":2000000}],"seen":["zz"]}""")
        assertTrue(timers(f).active.value.isEmpty())
        f.writeText("not json")
        assertTrue(timers(f).active.value.isEmpty())
    }

    @Test
    fun onlyASetTimerIsCalledSetAndItSaysKalivMustBeOpen() {
        val a = DesktopTimerAction(id, 3905, "æg")
        val timer = DesktopTimers.Timer(id, "æg", 3905, 0)
        val set = DesktopTimers.text(DesktopTimers.Outcome.Set(timer, notifies = true), a)
        assertTrue(set.contains("Timer sat") && set.contains("1 time 5 minutter 5 sekunder") && set.contains("kun, mens Kaliv er åben"))
        assertTrue(DesktopTimers.text(DesktopTimers.Outcome.Set(timer, notifies = false), a).contains("kun her i vinduet"))
        for (o in listOf(DesktopTimers.Outcome.Failed("storage"), DesktopTimers.Outcome.Failed("too_many_timers"))) {
            val s = DesktopTimers.text(o, a)
            assertTrue(s.contains("IKKE sat") && !s.contains("Timer sat"), s)
        }
        assertEquals("4:59", remaining(298_500))
        assertEquals("0:00", remaining(-5))
        assertEquals("1:02:03", remaining(3_723_000))
    }
}
