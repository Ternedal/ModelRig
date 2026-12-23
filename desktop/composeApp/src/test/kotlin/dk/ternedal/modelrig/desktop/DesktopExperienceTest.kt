@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.runtime.Composable
import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.Density
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Real Compose layout and event handlers. No system credentials, real rig or profile. */
class DesktopExperienceTest {
    private fun tree(node: SemanticsNode): List<SemanticsNode> = listOf(node) + node.children.flatMap(::tree)

    private fun ImageComposeScene.nodes() = tree(semanticsOwners.first().rootSemanticsNode)

    private fun SemanticsNode.label() = config.getOrNull(SemanticsProperties.Text)?.firstOrNull()?.text

    private fun ImageComposeScene.drawFrame() {
        repeat(3) { render().close() }
    }

    private fun ImageComposeScene.click(label: String) {
        val button = nodes().first { it.label() == label && it.config.getOrNull(SemanticsActions.OnClick) != null }
        assertTrue(button.boundsInRoot.width > 32f, "Clipped control: $label")
        assertTrue(button.config.getOrNull(SemanticsActions.OnClick)!!.action!!.invoke())
        drawFrame()
    }

    private fun ImageComposeScene.hasComposer() = nodes().any {
        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true
    }

    private fun withScene(
        width: Int, height: Int, scale: Float, content: @Composable () -> Unit, check: ImageComposeScene.() -> Unit,
    ) = UiThread.run {
        // One block on the UI thread: nothing loaded meanwhile can land between two steps.
        val scene = ImageComposeScene((width * scale).toInt(), (height * scale).toInt(), density = Density(scale),
            coroutineContext = UiThread, content = content)
        try {
            scene.drawFrame()
            scene.check()
        } finally {
            scene.close()
        }
    }

    @Test
    fun navigationAndDraftSurvivePageAndThemeChangesAtMinimumAndDefaultSizes() {
        val sizing = desktopWindowSizing(false, false, false)
        val sizes = listOf(
            Triple(sizing.minimumWidthDp, sizing.minimumHeightDp, 1f),
            Triple(sizing.initialWidthDp, sizing.initialHeightDp, 1.25f),
            Triple(sizing.minimumWidthDp, sizing.minimumHeightDp, 1.5f),
        )
        for ((width, height, density) in sizes) {
            DesktopChatDb(":memory:").use { db ->
                db.putSetting("localUrl", "invalid address")
                db.putSetting("localModel", "long-model-".repeat(36))
                withScene(width, height, density, { DesktopWorkspace(db) { null } }) {
                    assertTrue(hasComposer())
                    assertFalse(nodes().any { it.label() == "Computer-use" })
                    for (toggle in listOf("Lyst tema", "Mørkt tema")) {
                        val log = nodes().single { it.label() == "Handlingslog" }.boundsInRoot
                        assertTrue(log.width > 130 * density && log.height <= 48 * density)
                        assertTrue(log.left >= 0 && log.bottom <= height * density)
                        click(toggle)
                    }
                    click("Lav en plan")
                    for (page in listOf("Samtaler", "Modeller", "Dokumenter", "Agent", "Indstillinger")) {
                        click(page)
                        assertFalse(hasComposer(), "Chat composer on $page")
                        assertTrue(nodes().any { it.label() == page && it.config.getOrNull(SemanticsProperties.Selected) == true })
                    }
                    for (tab in listOf("Instruktioner", "Cloud", "Avanceret", "Forbindelse")) click(tab)
                    click("Til chat")
                    assertTrue(hasComposer())
                    assertTrue(nodes().any { it.config.getOrNull(SemanticsProperties.EditableText)?.text == "Lav en trinvis plan for " })
                    assertTrue(db.listConversations().isEmpty(), "Prompt shortcut sent a turn")
                }
            }
        }
    }

    @Test
    fun documentFailureIsNotAnEmptyCollectionAndRetryActuallyCallsBack() {
        var retries = 0
        withScene(760, 550, 1f, {
            DesktopExperienceTheme(false) {
                KalivContextPanel(DocumentList.Failed, null, false, false, false, { retries++ }, {}, {}, {}, {})
            }
        }) {
            assertFalse(nodes().any { it.label() == "Ingen kilder endnu" })
            click("Prøv igen")
            assertEquals(1, retries)
        }
    }

    @Test
    fun longDocumentNameLeavesBothSendAndDeselectAccessible() {
        val longName = "kilde".repeat(100)
        var cleared = false
        var sent = false
        withScene(740, 330, 1f, {
            DesktopExperienceTheme(true) {
                ChatComposer("Kladde", {}, enabled = true, canSend = true, readOnly = false,
                    ragOn = true, source = longName, onDocuments = {}, onClearDocuments = { cleared = true },
                    toolsOn = false, toolsReady = true, onTools = {}, onSettings = {}, onSend = { sent = true })
            }
        }) {
            val send = nodes().single {
                it.config.getOrNull(SemanticsProperties.ContentDescription)?.any { label -> label.startsWith("Send besked") } == true
            }
            assertTrue(send.boundsInRoot.width >= 40 && send.boundsInRoot.right <= 740)
            assertTrue(nodes().single { it.label() == longName }.boundsInRoot.height <= 48)
            click("Fravælg")
            assertTrue(cleared)
            assertFalse(sent)
        }
    }

    @Test
    fun bothWorkspacePalettesMaintainReadableText() {
        fun checkInk(ink: Color, surface: Color) {
            val high = maxOf(ink.luminance(), surface.luminance())
            val low = minOf(ink.luminance(), surface.luminance())
            assertTrue((high + .05f) / (low + .05f) >= 4.5f, "$ink on $surface")
        }
        for (c in listOf(midnight, daylight)) {
            for (background in listOf(c.Graphite, c.Surface, c.SurfaceHigh, c.ShellRail)) {
                for (ink in listOf(c.TextHigh, c.TextMuted, c.Signal, c.Warning, c.Danger, c.ShellInactiveText)) {
                    checkInk(ink, background)
                }
            }
            checkInk(c.Graphite, c.Signal)
        }
    }
}
