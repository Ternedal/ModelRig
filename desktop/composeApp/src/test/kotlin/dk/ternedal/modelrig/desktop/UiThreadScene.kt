@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.runtime.Composable
import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.unit.Density
import java.awt.EventQueue
import kotlin.coroutines.CoroutineContext
import kotlinx.coroutines.CoroutineDispatcher

/**
 * A rendered workspace belongs to one thread, as in the app's window: it is composed, drawn, read,
 * acted on and closed on the Swing EDT, and its coroutines resume there.
 *
 * ImageComposeScene's own default is Unconfined. Work that comes back from an IO step then changes
 * the scene on the IO thread while the test draws or closes it: a line that is never shown (main
 * f2de28ec), or "LayoutNode not found in RectList" from close() (#2673, 23/12). Every test that
 * renders DesktopWorkspace uses [uiThreadScene] and touches the scene inside [onUiThread].
 */
internal fun <T> onUiThread(block: () -> T): T {
    if (EventQueue.isDispatchThread()) return block()
    var result: Result<T>? = null
    EventQueue.invokeAndWait { result = runCatching(block) }
    return result!!.getOrThrow()
}

internal object UiThreadDispatcher : CoroutineDispatcher() {
    override fun dispatch(context: CoroutineContext, block: Runnable) = EventQueue.invokeLater(block)
}

internal fun uiThreadScene(
    width: Int = 1240, height: Int = 820, density: Float = 1f, content: @Composable () -> Unit,
): ImageComposeScene = onUiThread {
    ImageComposeScene(width, height, Density(density), coroutineContext = UiThreadDispatcher, content = content)
}

internal fun ImageComposeScene.closeOnUiThread() = onUiThread { close() }
