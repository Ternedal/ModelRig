package dk.ternedal.modelrig.desktop

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.desktop.net.ControlCenterNexusCatalogClient
import dk.ternedal.modelrig.desktop.net.NexusCatalog
import dk.ternedal.modelrig.desktop.net.NexusCatalogEntry
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

internal fun desktopNexusOperationLabel(operation: String): String = when (operation) {
    "read" -> "læser"
    "write" -> "skriver (kræver bekræftelse)"
    "destructive" -> "destruktiv (kræver bekræftelse)"
    else -> "ukendt"
}

internal fun desktopNexusClassificationLabel(value: String): String = when (value) {
    "public" -> "offentlige data"
    "location" -> "lokation"
    "personal" -> "persondata"
    "sensitive" -> "følsomme data"
    else -> "ukendt"
}

internal fun desktopNexusAgeLabel(seconds: Long?): String = when {
    seconds == null || seconds < 0 -> "ukendt alder"
    seconds < 120 -> "eksporteret for under 2 minutter siden"
    seconds < 2 * 3600 -> "eksporteret for ${seconds / 60} minutter siden"
    seconds < 2 * 86400 -> "eksporteret for ${seconds / 3600} timer siden"
    else -> "eksporteret for ${seconds / 86400} dage siden"
}

internal fun desktopNexusCatalogStateText(catalog: NexusCatalog): String = when (catalog.state) {
    "empty" -> "Intet katalog importeret. Operatøren importerer en snapshot-fil fra KalivNexus på riggen."
    "unavailable" -> "Kataloget kan ikke læses på riggen lige nu."
    else -> if (catalog.entries.isEmpty()) {
        "Snapshottet indeholder ingen godkendte kapabiliteter."
    } else {
        "${catalog.entries.size} kapabiliteter godkendt i KalivNexus."
    }
}

internal fun desktopNexusCatalogError(raw: String?): String {
    val message = raw.orEmpty()
    return when {
        message.contains("(401)") -> "Ikke godkendt. Parringen mangler eller er udløbet."
        message.contains("(502)") -> "Nexus-kataloget er ikke tilgængeligt fra riggen lige nu."
        message.contains("rejected") -> "Riggen sendte et katalog, der ikke overholder kontrakten. Det vises ikke."
        message.contains("Connection refused", ignoreCase = true) ||
            message.contains("ConnectException") -> "Kan ikke nå riggen for Nexus-kataloget."
        // Unknown text is never echoed (paths, endpoints, token-like strings).
        else -> "Nexus-kataloget kunne ikke hentes."
    }
}

/**
 * X-A05b2: capabilities approved in KalivNexus, shown as a catalog in the desktop
 * Control Center only (Anders 2026-12-19, ModelRig #2541). Nothing here can be
 * activated or run; there are deliberately no buttons on the entries.
 *
 * The backend route is exact default-off (KALIV_NEXUS_CATALOG_API=1, Anders 2026-12-20,
 * #2541): a 404 means the feature is absent and the section stays invisible.
 */
@Composable
internal fun DesktopControlCenterNexusCatalogSection(
    baseUrl: String,
    token: String,
    refreshGeneration: Int,
) {
    var loading by remember { mutableStateOf(false) }
    var catalog by remember { mutableStateOf<NexusCatalog?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var absent by remember { mutableStateOf(true) }

    LaunchedEffect(baseUrl, token, refreshGeneration) {
        if (baseUrl.isBlank() || token.isBlank()) {
            catalog = null
            error = null
            absent = true
            loading = false
            return@LaunchedEffect
        }
        loading = true
        error = null
        val result = withContext(Dispatchers.IO) {
            runCatching { ControlCenterNexusCatalogClient(baseUrl, token).catalog() }
        }
        result.onSuccess {
            catalog = it
            error = null
            absent = it == null
        }.onFailure {
            catalog = null
            error = desktopNexusCatalogError(it.message)
            absent = false
        }
        loading = false
    }

    // Default-off (404) or not yet answered: nothing is shown, not even the heading.
    if (absent) return

    Column(Modifier.padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(
                    "Godkendt i KalivNexus",
                    color = KalivTheme.colors.TextHigh,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    "Katalog, ikke værktøjer · intet er aktivt · kun læsning",
                    color = KalivTheme.colors.TextMuted,
                    fontSize = 10.sp,
                )
            }
            if (loading) {
                CircularProgressIndicator(
                    modifier = Modifier.height(18.dp),
                    strokeWidth = 2.dp,
                    color = KalivTheme.colors.Signal,
                )
            }
        }

        error?.let {
            NexusNeutralCard {
                Text("Nexus-katalog ikke tilgængeligt", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
                Text(it, color = KalivTheme.colors.TextMuted, fontSize = 12.sp)
            }
        }

        catalog?.let { current ->
            NexusNeutralCard {
                Text(desktopNexusCatalogStateText(current), color = KalivTheme.colors.TextHigh, fontSize = 12.sp)
                if (current.state == "imported") {
                    Text(
                        "Generation ${current.generation} · ${desktopNexusAgeLabel(current.ageSeconds)} · " +
                            "importeret ${current.importedAt}",
                        color = KalivTheme.colors.TextMuted,
                        fontSize = 10.sp,
                    )
                    Text(
                        "Viser godkendelsen på eksporttidspunktet. Filen er ikke signeret: " +
                            "operatørens import er tillidsgrænsen.",
                        color = KalivTheme.colors.TextMuted,
                        fontSize = 10.sp,
                    )
                }
            }
            current.entries.forEach { NexusEntryCard(it) }
        }
    }
}

@Composable
private fun NexusEntryCard(entry: NexusCatalogEntry) {
    NexusNeutralCard {
        Text(entry.displayName, color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
        Text(
            "${entry.capabilityId} · ${entry.providerId} · ikke aktiv",
            color = KalivTheme.colors.TextMuted,
            fontSize = 10.sp,
        )
        Text(entry.description, color = KalivTheme.colors.TextMuted, fontSize = 12.sp)
        Text(
            "${desktopNexusOperationLabel(entry.operation)} · ${desktopNexusClassificationLabel(entry.dataClassification)}" +
                if (entry.externalTransfer) " · sendes til ekstern tjeneste" else "",
            color = KalivTheme.colors.TextMuted,
            fontSize = 10.sp,
        )
        // Hosts are plain text, never links: the catalog fetches nothing.
        Text("Værter: ${entry.allowedHosts.joinToString()}", color = KalivTheme.colors.TextMuted, fontSize = 10.sp)
        Text(
            "Godkendt af ${entry.reviewer} · ${entry.reviewedAt} · manifest ${entry.manifestSha256.take(12)}…",
            color = KalivTheme.colors.TextMuted,
            fontSize = 10.sp,
        )
    }
}

@Composable
private fun NexusNeutralCard(content: @Composable () -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(KalivTheme.colors.Surface, RoundedCornerShape(12.dp))
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        content()
    }
}
