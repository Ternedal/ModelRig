package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.DesktopClientActions
import dk.ternedal.modelrig.desktop.net.DesktopTimerAction
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

/**
 * #2166 (option A) on the desktop: an approved timer rings in Kaliv on THIS pc.
 *
 * There is no OS alarm behind it: the app schedules it, so it rings only while
 * Kaliv is open, and every "sat" line says so. Active timers are kept in
 * `~/.modelrig/timers.json` so a restart re-arms what is still ahead and reports
 * what ran out while Kaliv was closed. A replayed action id never sets a second
 * timer within the 48 h replay horizon. The label is the user's text and is never logged.
 */
class DesktopTimers(
    private val file: File?,
    private val notifier: Notifier,
    private val now: () -> Long = System::currentTimeMillis,
    private val schedule: (delayMs: Long, run: () -> Unit) -> Cancel = executorSchedule(),
) {
    fun interface Cancel { fun cancel() }

    /** The pc's way to get attention. [available] false: only the in-window alert exists. */
    interface Notifier {
        val available: Boolean
        fun notify(title: String, text: String)
    }

    @Serializable
    data class Timer(val id: String, val label: String, val durationS: Int, val fireAtMs: Long)

    /** An action id already acted on, and when (wall clock): the replay guard. */
    @Serializable
    data class Seen(val id: String, val atMs: Long)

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
    /** Timers that ran out while Kaliv was closed: shown once, never rung. */
    val missed: StateFlow<List<Timer>> = _missed

    init {
        val saved = load()
        val t = now()
        val (ahead, expired) = saved.active.partition { it.fireAtMs > t }
        synchronized(lock) {
            seen = prune(saved.seen.filter { DesktopClientActions.isActionId(it.id) }, t)
            _active.value = ahead
            _missed.value = expired
            ahead.forEach { arm(it) }
            if (expired.isNotEmpty()) save()
        }
    }

    fun set(action: DesktopTimerAction): Outcome {
        synchronized(lock) {
            seen = prune(seen, now())
            if (seen.any { it.id == action.actionId } || _active.value.any { it.id == action.actionId }) {
                return Outcome.Duplicate
            }
            if (_active.value.size >= MAX_ACTIVE) return Outcome.Failed("too_many_timers")
            if (seen.size >= MAX_SEEN) return Outcome.Failed("too_many_recent")
            val timer = Timer(action.actionId, action.label, action.durationS, now() + action.durationS * 1000L)
            val before = _active.value
            val beforeSeen = seen
            _active.value = before + timer
            seen = seen + Seen(timer.id, now())
            if (!save()) {
                _active.value = before
                seen = beforeSeen
                return Outcome.Failed("storage")
            }
            arm(timer)
            return Outcome.Set(timer, notifier.available)
        }
    }

    fun cancel(id: String): Boolean {
        synchronized(lock) {
            val hit = _active.value.firstOrNull { it.id == id } ?: return false
            armed.remove(id)?.cancel()
            _active.value = _active.value - hit
            save()
            return true
        }
    }

    fun stop(id: String) {
        synchronized(lock) { _ringing.value = _ringing.value.filter { it.id != id } }
    }

    fun dismissMissed() {
        synchronized(lock) { _missed.value = emptyList() }
    }

    private fun arm(t: Timer) {
        armed[t.id] = schedule((t.fireAtMs - now()).coerceAtLeast(0)) { fire(t.id) }
    }

    internal fun fire(id: String) {
        val timer = synchronized(lock) {
            armed.remove(id)
            val hit = _active.value.firstOrNull { it.id == id } ?: return
            _active.value = _active.value - hit
            _ringing.value = _ringing.value + hit
            save()
            hit
        }
        runCatching { notifier.notify("Tiden er gået", title(timer)) }
    }

    private fun load(): Saved {
        val f = file ?: return Saved()
        return runCatching { json.decodeFromString<Saved>(f.readText()) }.getOrElse { Saved() }
            .let { s -> s.copy(active = s.active.filter(::sane)) }
    }

    private fun sane(t: Timer) = DesktopClientActions.isActionId(t.id) && DesktopClientActions.validLabel(t.label) &&
        t.durationS in DesktopClientActions.MIN_SECONDS..DesktopClientActions.MAX_SECONDS

    private fun save(): Boolean {
        val f = file ?: return true
        return runCatching {
            f.parentFile?.mkdirs()
            val tmp = File(f.parentFile, f.name + ".tmp")
            tmp.writeText(json.encodeToString(Saved(_active.value, seen)))
            Files.move(tmp.toPath(), f.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
        }.isSuccess
    }

    companion object {
        const val MAX_ACTIVE = 20
        const val MAX_SEEN = 500
        /** An acted-on id is remembered this long (twice the longest timer); kept if stamped in the future. */
        const val SEEN_HORIZON_MS = 48L * 60 * 60 * 1000

        fun prune(seen: List<Seen>, nowMs: Long): List<Seen> = seen.filter { it.atMs > nowMs - SEEN_HORIZON_MS }
        private val json = Json { ignoreUnknownKeys = true }

        fun defaultFile(): File = File(File(System.getProperty("user.home"), ".modelrig"), "timers.json")

        fun executorSchedule(
            executor: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { r ->
                Thread(r, "kaliv-timers").apply { isDaemon = true }
            },
        ): (Long, () -> Unit) -> Cancel = { delay, run ->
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
                Outcome.Duplicate -> "⏱ Den timer er allerede sat på denne pc — der blev ikke sat en til."
                is Outcome.Failed ->
                    when (outcome.reason) {
                        "too_many_timers" -> "⏱ Timeren blev IKKE sat: der kører allerede $MAX_ACTIVE timere."
                        "too_many_recent" -> "⏱ Timeren blev IKKE sat: der er sat for mange timere det seneste døgn."
                        else -> "⏱ Timeren blev IKKE sat: den kunne ikke gemmes på denne pc (${outcome.reason})."
                    }
            }
        }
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
