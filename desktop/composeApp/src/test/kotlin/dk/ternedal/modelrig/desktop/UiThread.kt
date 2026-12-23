package dk.ternedal.modelrig.desktop

import java.awt.EventQueue
import kotlin.coroutines.CoroutineContext
import kotlinx.coroutines.CoroutineDispatcher

/**
 * For tests that host [DesktopWorkspace]: the scene is made, drawn, read and acted on on the
 * Swing EDT, and its coroutines resume there, as in the app's window.
 *
 * ImageComposeScene's own default is Unconfined. What the workspace loads on an IO thread (the
 * models, the documents, the media) then changes the screen from that thread while the test
 * draws it: main f2de28ec went red on it (#2667), and [DesktopExperienceTest] failed 3 of 9
 * runs with "LayoutNode not found in RectList".
 */
internal object UiThread : CoroutineDispatcher() {
    override fun dispatch(context: CoroutineContext, block: Runnable) = EventQueue.invokeLater(block)

    fun <T> run(block: () -> T): T {
        if (EventQueue.isDispatchThread()) return block()
        var result: Result<T>? = null
        EventQueue.invokeAndWait { result = runCatching(block) }
        return result!!.getOrThrow()
    }
}
