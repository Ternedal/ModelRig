package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.layout.Box
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.Density
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import com.github.takahirom.roborazzi.captureRoboImage
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** U5-V6e: the menu against the approved design, and with Android's text at 200 %. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class KalivMenuScreenshotTest {
    @get:Rule
    val compose = createComposeRule()

    @Composable
    private fun Menu(rigChosen: Boolean) {
        Surface(color = KalivTheme.colors.background) {
            KalivMenuDrawer(
                open = true, onOpenChange = {}, items = kalivMenuItems(hasRig = true, rigChosen = rigChosen),
                footer = kalivMenuFooter(rigChosen = rigChosen, cloudStepsIn = false), onPick = {},
            ) { Box {} }
        }
    }

    private fun take(name: String, dark: Boolean = true, scale: Float = 1f, rigChosen: Boolean = true) {
        compose.setContent {
            CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, scale)) {
                ModelRigTheme(dark = dark) { Menu(rigChosen) }
            }
        }
        compose.onRoot().captureRoboImage("src/test/screenshots/$name.png")
    }

    @Test fun menuDark() = take("menu_dark")
    @Test fun menuLight() = take("menu_light", dark = false)
    @Test fun menuCloud() = take("menu_cloud_dark", rigChosen = false)
    @Test fun menuLargeText() = take("menu_200_dark", scale = 2f)
}
