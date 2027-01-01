package dk.ternedal.modelrig.ui

import android.content.Intent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.KalivBodyBridge
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.RigTools
import dk.ternedal.modelrig.ui.components.KalivSwitch
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.KalivTokens

/** Said as narrowly as the routes are (TurnRouter, CloudFallbackPolicy); the switches decide no more than this. */
internal object CloudChoiceText {
    fun stepsIn(on: Boolean) = if (on) {
        "Slået til. Kan riggen ikke svare på en almindelig besked, kan den blive sendt til cloud, uden billeder. Gælder ikke, når RAG eller Tools er slået til."
    } else {
        "Slået fra. Kaliv skifter ikke selv til cloud."
    }

    fun voice(on: Boolean) =
        if (on) "Slået til. Det, du siger, sendes som tekst til cloud." else "Slået fra. Stemmen bruger din rig."

    fun documents(on: Boolean) = if (on) {
        "Slået til. Når cloud svarer med dine dokumenter, finder riggen uddragene, og cloud får dem."
    } else {
        "Slået fra. Uddrag, riggen finder i dine dokumenter, sendes ikke til cloud."
    }

    const val ALWAYS = "Cloud får ikke samtalens tidligere beskeder. Værktøjer har deres egne regler på riggen, også for hvad cloud må se."
}

/** What the cloud may do. Each line says what is true now, not what the switch is called (U5-V6e). */
@Composable
internal fun CloudChoices(store: TokenStore, hasRig: Boolean, onChanged: () -> Unit = {}) {
    var stepsIn by remember { mutableStateOf(store.autoCloudFallback) }
    var voice by remember { mutableStateOf(store.voiceUsesCloud) }
    var documents by remember { mutableStateOf(store.allowRagCloud) }
    SettingsCard {
        if (hasRig) {
            SwitchRow(
                "Brug cloud, når riggen er nede",
                CloudChoiceText.stepsIn(stepsIn),
                stepsIn,
            ) { stepsIn = it; store.autoCloudFallback = it; onChanged() }
            SwitchRow(
                "Stemmesvar fra cloud",
                CloudChoiceText.voice(voice),
                voice,
            ) { voice = it; store.voiceUsesCloud = it; onChanged() }
            SwitchRow(
                "Dokumentuddrag må sendes til cloud",
                CloudChoiceText.documents(documents),
                documents,
            ) { documents = it; store.allowRagCloud = it; onChanged() }
        }
        Text(
            CloudChoiceText.ALWAYS,
            color = KalivTheme.colors.textMuted,
            fontSize = 13.sp,
            modifier = Modifier.padding(horizontal = 18.dp, vertical = 12.dp),
        )
    }
}

/** What is neither the rig nor the cloud. [onLookForUpdate] is null while there is no chat to answer in. */
@Composable
internal fun MoreChoices(
    store: TokenStore,
    hasRig: Boolean,
    darkMode: Boolean,
    onDark: (Boolean) -> Unit,
    onLookForUpdate: (() -> Unit)?,
) {
    val context = LocalContext.current
    var tools by remember { mutableStateOf(false) }
    SettingsCard {
        SwitchRow("Mørkt udseende", if (darkMode) "Slået til" else "Slået fra", darkMode, onDark)
        if (hasRig) {
            LinkRow("Personer", "Hvem Kaliv er, når din rig svarer") {
                context.startActivity(Intent(context, MainActivity::class.java).putExtra(MainActivity.EXTRA_PERSONS, true))
            }
            LinkRow("Værktøjer", "Hvad Kaliv må bruge på din rig") { tools = true }
            // Kaliv Body is its own app. It is given the rig and this phone's token, and only that package is.
            LinkRow("Krop", "Åbner Kaliv Body, hvis den er installeret") {
                val launch = KalivBodyBridge.launchIntent(context, store.baseUrl.orEmpty(), store.token.orEmpty())
                if (launch != null) context.startActivity(launch)
                else android.widget.Toast.makeText(
                    context, "Kaliv Body er ikke installeret (${KalivBodyBridge.PACKAGE}).", android.widget.Toast.LENGTH_LONG,
                ).show()
            }
        }
        onLookForUpdate?.let {
            LinkRow("Søg efter opdatering", "Du har ${dk.ternedal.modelrig.BuildConfig.VERSION_NAME}", it)
        }
    }
    if (tools) ToolControlDialog(store) { tools = false }
}

@Composable
private fun SettingsCard(content: @Composable ColumnScope.() -> Unit) {
    Surface(
        color = KalivTheme.colors.surface,
        shape = RoundedCornerShape(17.dp),
        border = BorderStroke(KalivTokens.Layout.hairline, KalivTheme.colors.hairline),
    ) { Column(Modifier.fillMaxWidth().padding(vertical = 6.dp), content = content) }
}

@Composable
private fun SwitchRow(title: String, now: String, on: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .toggleable(value = on, role = Role.Switch, onValueChange = onChange)
            .heightIn(min = 56.dp)
            .padding(horizontal = 18.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RowText(title, now, Modifier.weight(1f))
        Spacer(Modifier.width(12.dp))
        // The row is the switch; this is its picture.
        KalivSwitch(checked = on, onCheckedChange = onChange, modifier = Modifier.clearAndSetSemantics { })
    }
}

@Composable
private fun LinkRow(title: String, about: String, onClick: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(role = Role.Button, onClick = onClick)
            .heightIn(min = 56.dp)
            .padding(horizontal = 18.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RowText(title, about, Modifier.weight(1f))
        Icon(painterResource(R.drawable.ic_kaliv_chevron_right), contentDescription = null, tint = KalivTheme.colors.textMuted, modifier = Modifier.size(18.dp))
    }
}

@Composable
private fun RowText(title: String, under: String, modifier: Modifier) {
    Column(modifier) {
        Text(title, color = KalivTheme.colors.textHigh, fontSize = 16.sp)
        Text(under, color = KalivTheme.colors.textMuted, fontSize = 13.sp)
    }
}

/** The rig's tools, and the brake for all of them. What the switches show is the rig's own answer. */
@Composable
internal fun ToolControlDialog(store: TokenStore, onDismiss: () -> Unit) {
    val rigTools = remember { RigTools.of(store.baseUrl ?: "", store.token) }
    LaunchedEffect(rigTools) { rigTools.open() }
    val registry = rigTools.registry
    val registryError = rigTools.error?.let { errorText(it) }
    AlertDialog(
        onDismissRequest = { onDismiss() },
        confirmButton = {
            TextButton(onClick = { onDismiss() }) { Text("Luk", color = KalivTheme.colors.signal) }
        },
        title = {
            Text("Værktøjer på riggen", color = KalivTheme.colors.textHigh,
                fontFamily = androidx.compose.ui.text.font.FontFamily.Serif)
        },
        text = {
            Column(Modifier.heightIn(max = 440.dp).verticalScroll(rememberScrollState())) {
                registryError?.let { Text(it, color = KalivTheme.colors.danger, fontSize = 13.sp) }
                val reg = registry
                if (reg == null && registryError == null) {
                    Text("Henter…", color = KalivTheme.colors.textMuted, fontSize = 13.sp)
                }
                // The brake is there from the first moment, whatever is being read and whatever the
                // switches show. It is gone only when the rig itself has said that all are off.
                if (!rigTools.confirmed || reg?.enabled == true) {
                    TextButton(enabled = !rigTools.changing, onClick = { rigTools.set(false, null) }) {
                        Text("Slå alle værktøjer fra", color = KalivTheme.colors.signal)
                    }
                }
                if (reg != null && !rigTools.confirmed && !rigTools.busy) {
                    Text("Sidst kendt. Riggen har ikke bekræftet det.", color = KalivTheme.colors.amber, fontSize = 13.sp)
                }
                if (reg != null && rigTools.busy) Text("Sidst kendt. Venter på riggen…", color = KalivTheme.colors.textMuted, fontSize = 13.sp)
                reg?.let { r ->
                    // The kill switch. Turning tools OFF is never
                    // confirmed and never delayed: an emergency
                    // brake that asks "are you sure" is not a brake.
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("Tool-laget på riggen", color = KalivTheme.colors.textHigh, fontSize = 14.sp)
                            Text(
                                if (r.enabled) "Aktivt" else "Slået fra — intet tool kan køre",
                                color = if (r.enabled) KalivTheme.colors.success else KalivTheme.colors.textMuted, fontSize = 11.sp,
                            )
                        }
                        Switch(
                            checked = r.enabled,
                            enabled = !rigTools.changing,
                            onCheckedChange = { rigTools.set(it, null) },
                        )
                    }
                    r.toolsDir?.let {
                        Text("Skrivninger lander i: $it", color = KalivTheme.colors.textMuted,
                            fontSize = 11.sp, lineHeight = 15.sp)
                    }
                    Spacer(Modifier.height(8.dp))
                    HorizontalDivider(color = KalivTheme.colors.hairline)
                    Spacer(Modifier.height(8.dp))
                    r.tools.forEach { tool ->
                        Row(
                            Modifier.fillMaxWidth().padding(vertical = 4.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(Modifier.weight(1f)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(tool.name, color = KalivTheme.colors.textHigh, fontSize = 13.sp)
                                    Spacer(Modifier.width(6.dp))
                                    // Writes are the ones that need a card.
                                    // Say so before anything is enabled.
                                    Text(
                                        if (tool.risk == "write") "SKRIVER" else "læser",
                                        color = if (tool.risk == "write") KalivTheme.colors.amber else KalivTheme.colors.textMuted,
                                        fontSize = 10.sp, fontWeight = FontWeight.Bold,
                                    )
                                }
                                Text(tool.description, color = KalivTheme.colors.textMuted,
                                    fontSize = 11.sp, lineHeight = 15.sp)
                            }
                            Switch(
                                checked = tool.enabled,
                                enabled = !rigTools.changing && r.enabled,
                                onCheckedChange = { rigTools.set(it, tool.name) },
                            )
                        }
                    }
                }
            }
        },
        containerColor = KalivTheme.colors.surfaceHigh,
    )
}
