package dk.ternedal.modelrig.desktop

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.TextButton
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.window.Popup
import kotlinx.coroutines.delay
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

/** The one place timers live in the desktop app (#2166 A). Created on first use, kept for the process. */
object DesktopTimersHost {
    private val real: DesktopTimers by lazy { DesktopTimers(DesktopTimers.defaultFile(), AwtTrayNotifier()) }

    /** Tests only: timers with no file, no tray and a scheduler that never runs (#2658). */
    @Volatile internal var forTests: DesktopTimers? = null

    val shared: DesktopTimers get() = forTests ?: real
}

/** A ringing timer, or ones that ran out while Kaliv was closed: a dialog that must be answered. */
@Composable
fun KalivTimerOverlay(timers: DesktopTimers) {
    val ringing by timers.ringing.collectAsState()
    val missed by timers.missed.collectAsState()
    val active by timers.active.collectAsState()
    val unarmed by timers.unarmed.collectAsState()
    // The list bottom right holds every timer that still counts against the limit: running ones and
    // ones the scheduler refused at start (unarmed). The one-time dialog below can be closed; the
    // unarmed timers stay here with their Annullér (review 6408252786: closing the dialog used to
    // leave them saved, counted and unreachable).
    val rows = timerListRows(active, unarmed)
    if (rows.isNotEmpty()) {
        var tick by remember { mutableLongStateOf(0L) }
        var cancelError by remember { mutableStateOf<String?>(null) }
        LaunchedEffect(active) {
            while (true) { tick += 1; delay(1000) }
        }
        Popup(alignment = Alignment.BottomEnd) {
            Surface(shape = RoundedCornerShape(10.dp), tonalElevation = 4.dp, shadowElevation = 4.dp,
                modifier = Modifier.padding(16.dp)) {
                // Up to MAX_ACTIVE (20) rows: scroll instead of growing past the window.
                Column(Modifier.padding(10.dp).heightIn(max = 360.dp).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    rows.forEach { row ->
                        val t = row.timer
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (row.unarmed) {
                                Text("⏸ " + DesktopTimers.title(t) + " · genoptages ved næste start")
                            } else {
                                val left = remember(tick, t) { remaining(timers.remainingMs(t)) } // re-read every second
                                Text("⏱ " + DesktopTimers.title(t) + " · " + left)
                            }
                            TextButton(onClick = {
                                cancelError = if (timers.cancel(t.id)) null
                                else if (row.unarmed) "Kunne ikke annulleres (kunne ikke gemmes) — den prøves stadig igen."
                                else "Kunne ikke annulleres (kunne ikke gemmes) — den kører stadig."
                            }) { Text("Annullér") }
                        }
                    }
                    cancelError?.let { Text(it) }
                }
            }
        }
    }
    var unarmedSeen by remember { mutableStateOf(false) }
    val first = ringing.firstOrNull()
    if (first != null) {
        AlertDialog(
            onDismissRequest = { },
            title = { Text("Tiden er gået", fontWeight = FontWeight.SemiBold) },
            text = { Text(DesktopTimers.title(first)) },
            confirmButton = { Button(onClick = { timers.stop(first.id) }) { Text("Stop") } },
        )
    } else if (unarmed.isNotEmpty() && !unarmedSeen) {
        AlertDialog(
            onDismissRequest = { },
            title = { Text("Timer kunne ikke genoptages", fontWeight = FontWeight.SemiBold) },
            text = {
                var unarmedError by remember { mutableStateOf<String?>(null) }
                Column {
                    unarmed.forEach { t ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(DesktopTimers.title(t))
                            TextButton(onClick = {
                                unarmedError = if (timers.cancel(t.id)) null
                                else "Kunne ikke annulleres (kunne ikke gemmes) — den prøves stadig igen."
                            }) { Text("Annullér") }
                        }
                    }
                    Spacer(Modifier.height(6.dp))
                    Text("Den ringer ikke nu. Den er gemt og prøves igen, næste gang Kaliv starter. Den står også i listen nederst til højre, hvor den kan annulleres.")
                    unarmedError?.let { Text(it) }
                }
            },
            confirmButton = { Button(onClick = { unarmedSeen = true }) { Text("OK") } },
        )
    } else if (missed.isNotEmpty()) {
        AlertDialog(
            onDismissRequest = { },
            title = { Text("Timer udløb, mens Kaliv var lukket", fontWeight = FontWeight.SemiBold) },
            text = {
                Column {
                    missed.forEach { Text(DesktopTimers.title(it)) }
                    Spacer(Modifier.height(6.dp))
                    Text("Den ringer kun, mens Kaliv er åben.")
                }
            },
            confirmButton = { Button(onClick = { timers.dismissMissed() }) { Text("OK") } },
        )
    }
}

/** One row of the timer list: a running timer, or one the scheduler refused at start. */
data class TimerRow(val timer: DesktopTimers.Timer, val unarmed: Boolean)

/** Every timer that counts against MAX_ACTIVE, running ones first: what the list shows, each cancellable. */
fun timerListRows(active: List<DesktopTimers.Timer>, unarmed: List<DesktopTimers.Timer>): List<TimerRow> =
    active.map { TimerRow(it, unarmed = false) } + unarmed.map { TimerRow(it, unarmed = true) }

/** "4:59" / "1:02:03" left; never negative. */
fun remaining(ms: Long): String {
    val total = (ms.coerceAtLeast(0) + 999) / 1000
    val h = total / 3600
    val m = (total % 3600) / 60
    val sec = total % 60
    return if (h > 0) "%d:%02d:%02d".format(h, m, sec) else "%d:%02d".format(m, sec)
}
