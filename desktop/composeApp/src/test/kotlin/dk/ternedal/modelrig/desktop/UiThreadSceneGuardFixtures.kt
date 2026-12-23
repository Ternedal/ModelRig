package dk.ternedal.modelrig.desktop

import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.unit.Density
import androidx.compose.ui.ImageComposeScene as Renamed

// Never run. UiThreadSceneGuardTest must find each of these ways round the shared scene.

@Suppress("unused")
internal class FixtureDirect { fun build() = ImageComposeScene(1, 1, Density(1f)) { } }

@Suppress("unused")
internal class FixtureAlias { fun build() = Renamed(1, 1, Density(1f)) { } }

private typealias Aliased = ImageComposeScene

@Suppress("unused")
internal class FixtureTypealias { fun build() = Aliased(1, 1, Density(1f)) { } }

private typealias Build = (
    Int, Int, Density, kotlin.coroutines.CoroutineContext, @androidx.compose.runtime.Composable () -> Unit,
) -> ImageComposeScene

@Suppress("unused")
internal class FixtureReference { val build: Build = ::ImageComposeScene }

@OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)
@Suppress("unused")
internal class FixtureOneShot { fun build() = androidx.compose.ui.renderComposeScene(1, 1) { } }

/** Only names it: ImageComposeScene(1, 1) in a comment or a string is no scene. */
@Suppress("unused")
internal class FixtureInnocent { val text = "ImageComposeScene(1, 1)" }

/** Compose moves a lambda like this into a class named after the file, not after this one. */
@Suppress("unused")
internal class FixtureComposableLambda {
    val content: @androidx.compose.runtime.Composable () -> Unit = { ImageComposeScene(1, 1, Density(1f)) { } }
}
