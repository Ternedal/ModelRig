package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.ui.theme.KalivTheme

/**
 * The line over the field when a picture goes with the next message. Where the words and the two
 * buttons do not fit side by side (a small phone, large text) the buttons go to the next line. In a
 * plain row the words got what was left, a few letters wide, and the line grew until the field and
 * Send were off the screen.
 */
@Composable
fun PendingPicture(saveEnabled: Boolean, onSave: () -> Unit, onRemove: () -> Unit) {
    FlowRow(
        Modifier.fillMaxWidth().padding(bottom = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        Text("🖼 Billede vedhæftet", color = KalivTheme.colors.signal, fontSize = 12.sp)
        FlowRow {
            TextButton(enabled = saveEnabled, onClick = onSave) {
                Text("＋ Til Dokumenter", color = KalivTheme.colors.signal, fontSize = 12.sp)
            }
            TextButton(onClick = onRemove) {
                Text("✕ Fjern", color = KalivTheme.colors.textMuted, fontSize = 12.sp)
            }
        }
    }
}
