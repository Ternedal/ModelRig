package dk.ternedal.modelrig.ui.chat

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import dk.ternedal.modelrig.logic.DeleteConversationText
import dk.ternedal.modelrig.ui.theme.KalivTheme

/** U5-V6b: asks before a conversation is deleted from this phone. [body] is [DeleteConversationText.body]. */
@Composable
fun DeleteConversationDialog(
    body: String,
    onKeep: () -> Unit,
    onDelete: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onKeep,
        title = { Text(DeleteConversationText.TITLE, color = KalivTheme.colors.textHigh) },
        text = { Text(body, color = KalivTheme.colors.textMuted) },
        dismissButton = {
            TextButton(onClick = onKeep) { Text(DeleteConversationText.KEEP, color = KalivTheme.colors.textHigh) }
        },
        confirmButton = {
            TextButton(onClick = onDelete) { Text(DeleteConversationText.DELETE, color = KalivTheme.colors.danger) }
        },
    )
}
