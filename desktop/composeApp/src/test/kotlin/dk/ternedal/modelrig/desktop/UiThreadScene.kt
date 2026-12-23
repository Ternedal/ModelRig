@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.runtime.Composable
import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.semantics.SemanticsConfiguration
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Density
import java.awt.EventQueue
import kotlin.coroutines.CoroutineContext
import kotlinx.coroutines.CoroutineDispatcher
import org.jetbrains.skia.Image

/**
 * A rendered workspace belongs to one thread, as in the app's window: it is composed, drawn, read,
 * acted on and closed on the Swing EDT, and its coroutines resume there.
 *
 * ImageComposeScene's own default is Unconfined. Work that comes back from an IO step then changes
 * the scene on the IO thread while the test draws or closes it: a line that is never shown (main
 * f2de28ec), or "LayoutNode not found in RectList" from close() (#2673, 23/12).
 *
 * The scene itself is private here, so a test cannot touch it from its own thread: every call goes
 * to the EDT, and what is on screen is handed out as copies ([SeenNode]), never as live nodes.
 */
internal class UiThreadScene(
    width: Int = 1240, height: Int = 820, density: Float = 1f,
    dispatcher: CoroutineDispatcher = UiThreadDispatcher, content: @Composable () -> Unit,
) {
    private val scene = onUiThread {
        ImageComposeScene(width, height, Density(density), coroutineContext = dispatcher, content = content)
    }

    fun render(nanoTime: Long = 0): Image = onUiThread { scene.render(nanoTime) }

    fun hasInvalidations(): Boolean = onUiThread { scene.hasInvalidations() }

    fun resize(width: Int, height: Int) = onUiThread { scene.constraints = Constraints.fixed(width, height) }

    fun close() = onUiThread { scene.close() }

    /** Each window or popup's root, copied with everything below it. */
    fun roots(): List<SeenNode> = onUiThread { scene.semanticsOwners.map { seen(it.rootSemanticsNode) } }

    fun nodes(): List<SeenNode> = roots().flatMap { it.tree() }

    private fun seen(n: SemanticsNode): SeenNode = SeenNode(n.config.copy(), n.boundsInRoot, n.children.map(::seen))
}

/** What a semantics node said when it was read. Its actions are live: call them in [onUiThread]. */
internal class SeenNode(val config: SemanticsConfiguration, val boundsInRoot: Rect, val children: List<SeenNode>) {
    fun tree(): List<SeenNode> = listOf(this) + children.flatMap { it.tree() }
}

internal fun <T> onUiThread(block: () -> T): T {
    if (EventQueue.isDispatchThread()) return block()
    var result: Result<T>? = null
    EventQueue.invokeAndWait { result = runCatching(block) }
    return result!!.getOrThrow()
}

internal object UiThreadDispatcher : CoroutineDispatcher() {
    override fun dispatch(context: CoroutineContext, block: Runnable) = EventQueue.invokeLater(block)
}
