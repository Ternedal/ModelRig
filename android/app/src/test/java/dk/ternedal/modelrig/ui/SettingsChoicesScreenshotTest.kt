package dk.ternedal.modelrig.ui

import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ApplicationProvider
import com.github.takahirom.roborazzi.RobolectricDeviceQualifiers
import com.github.takahirom.roborazzi.captureRoboImage
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.After
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** U5-V6e: what the cloud may do and the rest of the settings, as they are from the start. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = RobolectricDeviceQualifiers.Pixel6)
class SettingsChoicesScreenshotTest {
    @get:Rule
    val compose = createComposeRule()

    @Before fun keys() = FakeKeystore.install()
    @After fun noKeys() = FakeKeystore.remove()

    private fun take(name: String, dark: Boolean, scale: Float = 1f) {
        val store = TokenStore(ApplicationProvider.getApplicationContext<Context>())
        compose.setContent {
            CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, scale)) {
                ModelRigTheme(dark = dark) {
                    Column(Modifier.background(KalivTheme.colors.background).padding(20.dp)) {
                        CloudChoices(store, hasRig = true)
                        Spacer(Modifier.height(13.dp))
                        // No version line: it would change the picture at every release.
                        MoreChoices(store, hasRig = true, darkMode = dark, onDark = {}, onLookForUpdate = null)
                    }
                }
            }
        }
        compose.onRoot().captureRoboImage("src/test/screenshots/$name.png")
    }

    @Test fun settingsDark() = take("settings_choices_dark", dark = true)
    @Test fun settingsLight() = take("settings_choices_light", dark = false)
    @Test fun settingsLargeText() = take("settings_choices_200_dark", dark = true, scale = 2f)
}
