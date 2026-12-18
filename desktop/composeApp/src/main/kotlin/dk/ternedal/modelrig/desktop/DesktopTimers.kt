package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.DesktopClientActions
import dk.ternedal.modelrig.desktop.net.DesktopTimerAction
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.nio.channels.FileChannel
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.nio.file.StandardOpenOption
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

/**
 * #2166 (option A) on the desktop: an approved timer rings in Kaliv on THIS pc.
 *
 * There is no OS alarm behind it: the app schedules it, so it rings only while Kaliv
 * is open, and every "sat" line says so.
 *
 * Same rules as the Android client (#2536/#2537 reviews):
 * - Time is MONOTONIC while the process runs: a deadline and a seen-id age on
 *   [Clock.monoMs], tagged with the process [Clock.epoch]. A wall-clock change never
 *   stretches a countdown or ages an id. Across a restart the monotonic clock is gone:
 *   a deadline then falls back to the wall clock, and earlier ids are kept by count only.
 * - Duplicate check against everything stored, BEFORE any eviction.
 * - [set]: schedule first, then save; if the save fails the schedule is cancelled and the
 *   outcome is "IKKE sat". If scheduling throws, nothing was saved.
 * - [cancel]: the removal is saved FIRST; if that fails it returns false and the timer
 *   stays armed and listed -- a restart cannot resurrect a cancelled timer.
 * - The file: temp write + fsync, atomic rename, directory fsync where the OS allows it
 *   (Linux/macOS; Windows refuses a directory handle -- there the rename is atomic but
 *   its durability across a power loss rests on NTFS, recorded in [lastDirSyncFailed]).
 * - A timer that ran out while Kaliv was closed is shown once per start; if removing it
 *   cannot be saved it is shown again at the next start (at least once, never lost).
 *
 * The label is the user's text and is never logged.
 */
class DesktopTimers(
    private val file: File?,
    private val notifier: Notifier,
    private val clock: Clock = Clock.System,
    private val schedule: (delayMs: Long, run: () -> Unit) -> Cancel = executorSchedule(),
) {
    fun interface Cancel { fun cancel() }

    /** Wall clock, monotonic clock, and which process the monotonic values belong to. */
    interface Clock {
        fun wallMs(): Long
        fun monoMs(): Long
        val epoch: String

        object System : Clock {
            override fun wallMs() = java.lang.System.currentTimeMillis()
            override fun monoMs() = java.lang.System.nanoTime() / 1_000_000
            override val epoch: String = UUID.randomUUID().toString()
        }
    }

    /** The pc's way to get attention. [available] false: only the in-window alert exists. */
    interface Notifier {
        val available: Boolean
        fun notify(title: String, text: String)
    }

    @Serializable
    data class Timer(
        val id: String,
        val label: String,
        val durationS: Int,
        val fireAtWallMs: Long,
        val fireAtMonoMs: Long,
        val epoch: String,
    )

    /** An action id already acted on, and when -- on the monotonic clock of its process. */
    @Serializable
    data class Seen(val id: String, val atMonoMs: Long, val epoch: String)

    @Serializable
    private data class Saved(val active: List<Timer> = emptyList(), val seen: List<Seen> = emptyList())

    sealed interface Outcome {
        data class Set(val timer: Timer, val notifies: Boolean) : Outcome
        data object Duplicate : Outcome
        data class Failed(val reason: String) : Outcome
    }

    private val lock = Any()
    private val armed = mutableMapOf<String, Cancel>()
    private var seen: List<Seen> = emptyList()
    private val _active = MutableStateFlow<List<Timer>>(emptyList())
    private val _ringing = MutableStateFlow<List<Timer>>(emptyList())
    private val _missed = MutableStateFlow<List<Timer>>(emptyList())
    val active: StateFlow<List<Timer>> = _active
    val ringing: StateFlow<List<Timer>> = _ringing
    /** Timers that ran out while Kaliv was closed: shown, never rung. */
    val missed: StateFlow<List<Timer>> = _missed

    /** Tests only: make every save fail after the temp file, before the rename. */
    internal var failSavesForTest = false

    /** True when the last successful save could not fsync the directory. */
    @Volatile
    var lastDirSyncFailed = false
        private set

    /**
     * Timers the scheduler refused at start (#2537 review): kept on disk, never dropped, and
     * retried at the next start; shown in the window until then.
     */
    private val _unarmed = MutableStateFlow<List<Timer>>(emptyList())
    val unarmed: StateFlow<List<Timer>> = _unarmed

    init {
        val saved = load()
        synchronized(lock) {
            val (ahead, expired) = saved.active.partition { remainingMs(it) > 0 }
            val rebased = ahead.map { rebase(it) }
            // Every valid stored id is kept as loaded: the duplicate check in set() runs on the
            // full list, and only then does prune() make room (#2537 review).
            seen = saved.seen.filter { DesktopClientActions.isActionId(it.id) }.distinctBy { it.id }
            _missed.value = expired
            val (armedOk, refused) = rebased.partition { t -> runCatching { arm(t) }.isSuccess }
            _active.value = armedOk
            _unarmed.value = refused
            if (expired.isNotEmpty() || rebased.isNotEmpty()) save(armedOk, seen)
        }
    }

    fun remainingMs(t: Timer): Long =
        if (t.epoch == clock.epoch) t.fireAtMonoMs - clock.monoMs() else t.fireAtWallMs - clock.wallMs()

    private fun rebase(t: Timer): Timer {
        val left = remainingMs(t)
        return t.copy(fireAtWallMs = clock.wallMs() + left, fireAtMonoMs = clock.monoMs() + left, epoch = clock.epoch)
    }

    /** Current-process ids age on the monotonic clock; earlier ones are kept by count, leaving a slot. */
    private fun prune(list: List<Seen>): List<Seen> {
        val mono = clock.monoMs()
        val current = list.filter { it.epoch == clock.epoch && mono - it.atMonoMs < SEEN_HORIZON_MS }
        val earlier = list.filter { it.epoch != clock.epoch }
        return earlier.takeLast((MAX_SEEN - 1 - current.size).coerceAtLeast(0)) + current
    }

    fun set(action: DesktopTimerAction): Outcome {
        synchronized(lock) {
            if (seen.any { it.id == action.actionId } || _active.value.any { it.id == action.actionId } ||
                _unarmed.value.any { it.id == action.actionId }
            ) {
                return Outcome.Duplicate
            }
            val pruned = prune(seen)
            // An unarmed timer is still a timer the user has: it counts against the limit.
            if (_active.value.size + _unarmed.value.size >= MAX_ACTIVE) return Outcome.Failed("too_many_timers")
            if (pruned.size >= MAX_SEEN) return Outcome.Failed("too_many_recent")
            val left = action.durationS * 1000L
            val timer = Timer(action.actionId, action.label, action.durationS,
                clock.wallMs() + left, clock.monoMs() + left, clock.epoch)
            try {
                arm(timer)
            } catch (e: Exception) {
                return Outcome.Failed(e.javaClass.simpleName.ifEmpty { "Exception" })
            }
            val nextActive = _active.value + timer
            val nextSeen = pruned + Seen(timer.id, clock.monoMs(), clock.epoch)
            if (!save(nextActive, nextSeen)) {
                armed.remove(timer.id)?.cancel()
                return Outcome.Failed("storage")
            }
            _active.value = nextActive
            seen = nextSeen
            return Outcome.Set(timer, notifier.available)
        }
    }

    /**
     * True only when the removal is saved; false leaves it armed and listed, unchanged.
     * Also cancels a timer the scheduler refused at start, so it is not retried at the next start.
     */
    fun cancel(id: String): Boolean {
        synchronized(lock) {
            val hit = _active.value.firstOrNull { it.id == id }
            if (hit == null) {
                val unarmedHit = _unarmed.value.firstOrNull { it.id == id } ?: return false
                val nextUnarmed = _unarmed.value - unarmedHit
                if (!save(_active.value, seen, nextUnarmed)) return false
                _unarmed.value = nextUnarmed
                return true
            }
            val next = _active.value - hit
            if (!save(next, seen)) return false
            armed.remove(id)?.cancel()
            _active.value = next
            return true
        }
    }

    fun stop(id: String) {
        synchronized(lock) { _ringing.value = _ringing.value.filter { it.id != id } }
    }

    /** Dismiss the missed notice. Removal was saved at start; if not, it shows again next start. */
    fun dismissMissed() {
        synchronized(lock) { _missed.value = emptyList() }
    }

    private fun arm(t: Timer) {
        armed[t.id] = schedule(remainingMs(t).coerceAtLeast(0)) { fire(t.id) }
    }

    internal fun fire(id: String) {
        val timer = synchronized(lock) {
            armed.remove(id)
            val hit = _active.value.firstOrNull { it.id == id } ?: return
            val next = _active.value - hit
            // Rings whether or not the removal is saved; unsaved, the next start shows it as missed.
            save(next, seen)
            _active.value = next
            _ringing.value = _ringing.value + hit
            hit
        }
        runCatching { notifier.notify("Tiden er gået", title(timer)) }
    }

    private fun load(): Saved {
        val f = file ?: return Saved()
        return runCatching { json.decodeFromString<Saved>(f.readText()) }.getOrElse { Saved() }
            .let { s -> s.copy(active = s.active.filter(::sane).distinctBy { it.id }) }
    }

    private fun sane(t: Timer) = DesktopClientActions.isActionId(t.id) && DesktopClientActions.validLabel(t.label) &&
        t.durationS in DesktopClientActions.MIN_SECONDS..DesktopClientActions.MAX_SECONDS

    private fun save(active: List<Timer>, seenList: List<Seen>, unarmed: List<Timer> = _unarmed.value): Boolean {
        val f = file ?: return !failSavesForTest
        // A timer the scheduler refused at start stays on disk for the next start's retry.
        val onDisk = active + unarmed.filter { u -> active.none { it.id == u.id } }
        val dir = f.absoluteFile.parentFile
        val tmp = File(dir, f.name + ".tmp")
        return try {
            dir.mkdirs()
            FileOutputStream(tmp).use { out ->
                out.write(json.encodeToString(Saved(onDisk, seenList)).toByteArray(Charsets.UTF_8))
                out.fd.sync()
            }
            if (failSavesForTest) throw IOException("injected disk failure")
            Files.move(tmp.toPath(), f.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
            lastDirSyncFailed = !runCatching {
                FileChannel.open(dir.toPath(), StandardOpenOption.READ).use { it.force(true) }
            }.isSuccess
            true
        } catch (_: Exception) {
            tmp.delete()
            false
        }
    }

    companion object {
        const val MAX_ACTIVE = 20
        const val MAX_SEEN = 500
        /** An acted-on id is remembered this long on the monotonic clock (twice the longest timer). */
        const val SEEN_HORIZON_MS = 48L * 60 * 60 * 1000
        private val json = Json { ignoreUnknownKeys = true }

        fun defaultFile(): File = File(File(System.getProperty("user.home"), ".modelrig"), "timers.json")

        fun executorSchedule(
            executor: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { r ->
                Thread(r, "kaliv-timers").apply { isDaemon = true }
            },
        ): (Long, () -> Unit) -> Cancel = { delay, run ->
            // ScheduledExecutorService measures delays on System.nanoTime: monotonic.
            val f = executor.schedule(run, delay, TimeUnit.MILLISECONDS)
            Cancel { f.cancel(false) }
        }

        fun duration(seconds: Int): String {
            val h = seconds / 3600
            val m = (seconds % 3600) / 60
            val s = seconds % 60
            val parts = buildList {
                if (h > 0) add(if (h == 1) "1 time" else "$h timer")
                if (m > 0) add(if (m == 1) "1 minut" else "$m minutter")
                if (s > 0) add(if (s == 1) "1 sekund" else "$s sekunder")
            }
            return parts.joinToString(" ").ifEmpty { "0 sekunder" }
        }

        fun title(t: Timer): String = "Timer: ${duration(t.durationS)}" + if (t.label.isEmpty()) "" else " · ${t.label}"

        /** The chat line for an outcome. Only a set timer is called set, and it says it needs Kaliv open. */
        fun text(outcome: Outcome, action: DesktopTimerAction): String {
            val named = if (action.label.isEmpty()) "" else " («${action.label}»)"
            return when (outcome) {
                is Outcome.Set ->
                    "⏱ Timer sat i Kaliv på denne pc: ${duration(action.durationS)}$named. Den ringer kun, mens Kaliv er åben." +
                        if (outcome.notifies) "" else " Windows-notifikationer er ikke tilgængelige, så den vises kun her i vinduet."
                Outcome.Duplicate ->
                    "⏱ Den godkendelse er allerede behandlet på denne pc — der blev ikke sat en ny timer. " +
                        "Se de kørende timere nederst til højre."
                is Outcome.Failed ->
                    when (outcome.reason) {
                        "too_many_timers" -> "⏱ Timeren blev IKKE sat: der kører allerede $MAX_ACTIVE timere."
                        "too_many_recent" -> "⏱ Timeren blev IKKE sat: der er sat for mange timere de seneste 48 timer."
                        "storage" -> "⏱ Timeren blev IKKE sat: den kunne ikke gemmes på denne pc."
                        else -> "⏱ Timeren blev IKKE sat: den kunne ikke planlægges (${outcome.reason})."
                    }
            }
        }
    }
}

/**
 * Where a confirm answer's timer line goes (#2537 review): the timers themselves are set
 * whatever is on screen (the human approved them), but the line belongs to the
 * conversation that proposed the card. Saved there; shown only if it is still on screen.
 */
object TimerConfirmLine {
    suspend fun deliver(
        line: String,
        ownerConv: Long?,
        currentConv: () -> Long?,
        show: (String) -> Unit,
        persist: suspend (Long, String) -> Unit,
    ) {
        if (line.isBlank()) return
        if (ownerConv != null && currentConv() == ownerConv) show(line)
        if (ownerConv != null) persist(ownerConv, line)
    }
}

/** Windows' notification area through AWT. Unavailable (headless, no tray): only the in-window alert. */
class AwtTrayNotifier : DesktopTimers.Notifier {
    private val icon: java.awt.TrayIcon? by lazy {
        runCatching {
            if (java.awt.GraphicsEnvironment.isHeadless() || !java.awt.SystemTray.isSupported()) return@runCatching null
            val image = java.awt.image.BufferedImage(16, 16, java.awt.image.BufferedImage.TYPE_INT_ARGB)
            java.awt.TrayIcon(image, "Kaliv").also {
                it.isImageAutoSize = true
                java.awt.SystemTray.getSystemTray().add(it)
            }
        }.getOrNull()
    }

    override val available: Boolean get() = icon != null

    override fun notify(title: String, text: String) {
        runCatching { java.awt.Toolkit.getDefaultToolkit().beep() }
        icon?.displayMessage(title, text, java.awt.TrayIcon.MessageType.INFO)
    }
}
