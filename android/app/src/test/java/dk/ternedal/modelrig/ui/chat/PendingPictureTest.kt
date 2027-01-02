package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.getBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** The picture's line over the field: it may not eat the screen, however large the text is. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class PendingPictureTest {
    @get:Rule
    val compose = createComposeRule()

    private fun height(width: Dp, fontScale: Float): Dp {
        val pressed = mutableListOf<String>()
        compose.setContent {
            CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, fontScale)) {
                ModelRigTheme(dark = true) {
                    Box(Modifier.width(width).testTag("line")) {
                        PendingPicture(saveEnabled = true, onSave = { pressed += "save" }, onRemove = { pressed += "remove" })
                    }
                }
            }
        }
        val line = compose.onNodeWithTag("line").getBoundsInRoot()
        for (name in listOf("＋ Til Dokumenter", "✕ Fjern")) {
            val b = compose.onNodeWithText(name).getBoundsInRoot()
            assertTrue("$name: $b in $line", b.left >= line.left && b.right <= line.right && b.bottom <= line.bottom)
            compose.onNodeWithText(name).performClick()
        }
        assertEquals(listOf("save", "remove"), pressed)
        return line.bottom - line.top
    }

    @Test
    fun oneLineOnAnOrdinaryPhone() = height(387.dp, 1f).let { assertTrue("$it", it < 60.dp) }

    @Test
    fun twoLinesWithTextAtTwiceTheSize() = height(336.dp, 2f).let { assertTrue("$it", it < 120.dp) }

    @Test
    fun threeLinesAtMostOnTheSmallestPhone() = height(296.dp, 2f).let { assertTrue("$it", it < 180.dp) }
}
