package dk.ternedal.modelrig.ui

import android.Manifest
import android.app.Application
import android.content.Intent
import android.content.res.Configuration
import androidx.activity.compose.setContent
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.performClick
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.LifecycleOwner
import androidx.test.core.app.ApplicationProvider
import com.google.zxing.BarcodeFormat
import com.google.zxing.qrcode.QRCodeWriter
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.net.PairingLink
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import java.lang.reflect.Proxy
import java.nio.ByteBuffer
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executor
import java.util.concurrent.TimeUnit

/**
 * P2.1 on #2726: the scanner gives the camera back when it is left. MainActivity lives on when the
 * screen is turned, so nobody else does it. The real scanner runs in the real activity; only
 * CameraX itself is replaced, and it counts what is bound.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w800dp-h1280dp-port-hdpi")
class QrCameraReleaseTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private inner class FakeCamera : QrCamera {
        val bound = mutableListOf<Any>()
        val analyzers = mutableMapOf<ImageAnalysis, Pair<Executor, ImageAnalysis.Analyzer>>()
        var binds = 0
        var refuse = false
        val unbound = CountDownLatch(1)
        var closedWhenUnbound = -1
        var letGoByItself = 0
        var boundTo: LifecycleOwner? = null
        var duringBind: (() -> Unit)? = null

        override fun analyze(analysis: ImageAnalysis, executor: Executor, analyzer: ImageAnalysis.Analyzer) {
            analyzers[analysis] = executor to analyzer
        }

        override fun stopAnalyzing(analysis: ImageAnalysis) {
            analyzers.remove(analysis)
        }

        override fun bind(owner: LifecycleOwner, preview: Preview, analysis: ImageAnalysis) {
            if (refuse) throw IllegalArgumentException("no back camera")
            binds++
            bound.addAll(listOf(preview, analysis))
            boundTo = owner
            // As CameraX: when the lifecycle ends, what is bound to it is let go.
            owner.lifecycle.addObserver(
                LifecycleEventObserver { _, event ->
                    if (event == Lifecycle.Event.ON_DESTROY && analysis in bound) {
                        letGoByItself++
                        unbind(preview, analysis)
                    }
                },
            )
            duringBind?.invoke()
        }

        override fun unbind(preview: Preview, analysis: ImageAnalysis) {
            closedWhenUnbound = framesClosed
            unbound.countDown()
            bound.removeAll(setOf(preview, analysis))
        }
    }

    private val camera = FakeCamera()
    private var answers = mutableListOf<(QrCamera?) -> Unit>()
    private var late = false
    private var stays = false
    private var backs = 0
    private var open by mutableStateOf(true)
    private val links = mutableListOf<PairingLink>()
    private lateinit var app: ActivityController<MainActivity>

    @Before
    fun setUp() {
        shadowOf(ApplicationProvider.getApplicationContext<Application>()).grantPermissions(Manifest.permission.CAMERA)
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
    }

    private var ended = false

    private fun end() {
        if (!ended) app.pause().stop().destroy()
        ended = true
    }

    @After
    fun tearDown() = end()

    private fun show() {
        app.get().setContent {
            ModelRigTheme(dark = true) {
                if (open) {
                    QrScanScreen(
                        onBack = { backs++; if (!stays) open = false },
                        onLink = { links += it; open = false },
                        camera = { _, ready -> if (late) answers += ready else ready(camera) },
                    )
                } else {
                    Text("parring")
                }
            }
        }
        compose.waitForIdle()
    }

    private fun back() {
        compose.onNodeWithContentDescription("Tilbage").performClick()
        compose.waitForIdle()
    }

    /** Turned without a new activity, as the manifest promises. */
    private fun turn() {
        val before = app.get()
        app.configurationChange(
            Configuration(before.resources.configuration).apply {
                orientation = Configuration.ORIENTATION_LANDSCAPE
                screenWidthDp = 1280
                screenHeightDp = 800
            },
        )
        compose.waitForIdle()
        assertSame(before, app.get())
    }

    private fun nothingIsHeld() {
        assertEquals("still bound", emptyList<Any>(), camera.bound)
        assertTrue("still reading frames", camera.analyzers.isEmpty())
    }

    @Volatile
    private var framesClosed = 0
    private var picturesRead = 0

    /** One frame of a code the rig could show, as the camera gives it. */
    private fun frame(beforeRead: () -> Unit = {}): ImageProxy {
        val size = 240
        val matrix = QRCodeWriter().encode(
            LINK, BarcodeFormat.QR_CODE, size, size,
        )
        val bytes = ByteArray(size * size) { if (matrix.get(it % size, it / size)) 0 else 255.toByte() }
        val loader = javaClass.classLoader
        val plane = Proxy.newProxyInstance(loader, arrayOf(ImageProxy.PlaneProxy::class.java)) { _, m, _ ->
            if (m.name == "getBuffer") ByteBuffer.wrap(bytes) else error(m.name)
        } as ImageProxy.PlaneProxy
        return Proxy.newProxyInstance(loader, arrayOf(ImageProxy::class.java)) { _, m, _ ->
            when (m.name) {
                "getPlanes" -> { picturesRead++; beforeRead(); arrayOf(plane) }
                "getWidth", "getHeight" -> size
                "close" -> { framesClosed++; null }
                else -> error(m.name)
            }
        } as ImageProxy
    }

    private fun reader() = camera.analyzers.values.single()

    /** Waits until the frame thread has read what it was given. */
    private fun send(image: ImageProxy, to: Pair<Executor, ImageAnalysis.Analyzer> = reader()) {
        val read = CountDownLatch(1)
        to.first.execute { to.second.analyze(image); read.countDown() }
        assertTrue(read.await(10, TimeUnit.SECONDS))
        shadowOf(android.os.Looper.getMainLooper()).idle()
        compose.waitForIdle()
    }

    @Test
    fun backGivesTheCameraBackAndTurningDoesNotTakeItAgain() {
        show()
        assertEquals(2, camera.bound.size)
        back()
        nothingIsHeld()
        turn()
        nothingIsHeld()
        assertEquals(1, camera.binds)

        compose.runOnUiThread { open = true }
        compose.waitForIdle()
        assertEquals("opened again", 2, camera.bound.size)
        assertEquals(1, camera.analyzers.size)
        back()
        nothingIsHeld()
    }

    @Test
    fun turningWhileScanningKeepsTheOneCamera() {
        show()
        turn()
        assertEquals(1, camera.binds)
        assertEquals(2, camera.bound.size)
        send(frame())
        assertEquals("the code is still read", 1, links.size)
        nothingIsHeld()
    }

    @Test
    fun aFoundLinkGivesTheCameraBackAndIsDeliveredOnce() {
        show()
        val reader = reader()
        send(frame())
        assertEquals(1, links.size)
        nothingIsHeld()
        turn()
        nothingIsHeld()
        assertEquals(1, framesClosed)
        // CameraX may still hand over a frame it had begun on.
        reader.second.analyze(frame())
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals("a late frame", 1, links.size)
        assertEquals("a late frame is closed too", 2, framesClosed)
    }

    /**
     * The picture dies with the binding: however the camera is given back, a picture that is being
     * read is finished first. Without [given] the binding itself fails while one is read.
     */
    private fun aPictureIsFinishedFirst(given: (() -> Unit)?) {
        val reading = CountDownLatch(1)
        val read = CountDownLatch(1)
        var diedWhileRead = true
        val beginToRead = {
            val reader = reader()
            reader.first.execute {
                reader.second.analyze(
                    frame { reading.countDown(); diedWhileRead = camera.unbound.await(700, TimeUnit.MILLISECONDS) },
                )
                read.countDown()
            }
            assertTrue(reading.await(10, TimeUnit.SECONDS))
        }
        if (given == null) camera.duringBind = { beginToRead(); throw IllegalStateException("bound, and then not") }
        show()
        if (given != null) {
            beginToRead()
            given()
        }
        assertTrue(read.await(10, TimeUnit.SECONDS))
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertFalse("unbound while the picture was being read", diedWhileRead)
        assertEquals("closed before it was unbound", 1, camera.closedWhenUnbound)
        assertEquals("only the visit gives the camera back", 0, camera.letGoByItself)
        assertEquals(emptyList<PairingLink>(), links)
        nothingIsHeld()
    }

    @Test
    fun aPictureBeingCopiedWhenBackIsPressedIsFinishedFirst() = aPictureIsFinishedFirst { back() }

    @Test
    fun aPictureBeingCopiedWhenTheActivityEndsIsFinishedFirst() = aPictureIsFinishedFirst { end() }

    @Test
    fun aPictureBeingCopiedWhenBindingFailsIsFinishedFirst() = aPictureIsFinishedFirst(null)

    /** Android's own Back, which need not dispose of anything; here the screen never goes. */
    @Test
    fun androidsOwnBackCountsFromThePressToo() {
        stays = true
        show()
        val reader = reader()
        compose.runOnUiThread { app.get().onBackPressedDispatcher.onBackPressed() }
        nothingIsHeld()
        reader.second.analyze(frame())
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals(emptyList<PairingLink>(), links)
        assertEquals("the scanner took it, not the app", 1, backs)
        assertFalse(app.get().isFinishing)
    }

    /** The camera rests with the app in the background and comes back with it, still the same one. */
    @Test
    fun theCameraFollowsTheAppIntoTheBackgroundAndBack() {
        show()
        fun state() = camera.boundTo!!.lifecycle.currentState
        assertEquals(Lifecycle.State.RESUMED, state())
        app.pause().stop()
        assertEquals(Lifecycle.State.CREATED, state())
        assertEquals(2, camera.bound.size)
        app.restart().start().resume()
        assertEquals(Lifecycle.State.RESUMED, state())
        assertEquals(1, camera.binds)
        back()
        assertEquals("CameraX can forget the visit", Lifecycle.State.DESTROYED, state())
        nothingIsHeld()
    }

    /** Between the press and the moment the screen is gone; here it never goes. */
    @Test
    fun backCountsFromThePressAndNotFromWhenTheScreenIsGone() {
        stays = true
        show()
        val reader = reader()
        back()
        nothingIsHeld()
        reader.second.analyze(frame())
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals(emptyList<PairingLink>(), links)
        assertEquals("and its picture is not read", 0, picturesRead)
        assertEquals(1, framesClosed)
    }

    @Test
    fun aCameraThatAnswersRightAfterThePressIsNeverBound() {
        stays = true
        late = true
        show()
        back()
        compose.runOnUiThread { answers.single()(camera) }
        assertEquals(0, camera.binds)
        nothingIsHeld()
    }

    /** Looking for a code can take long. The main thread does not wait for it. */
    @Test
    fun leavingDoesNotWaitForTheCodeToBeRead() {
        val looking = CountDownLatch(1)
        val left = CountDownLatch(1)
        val read = CountDownLatch(1)
        val session = QrCameraSession(
            main = { it.run() },
            onLink = { links += it },
            onError = { error("no camera") },
            decode = { _, _, _ -> looking.countDown(); left.await(10, TimeUnit.SECONDS); LINK },
        )
        compose.runOnUiThread { session.start(app.get(), { _, ready -> ready(camera) }, app.get()) { } }
        val reader = reader()
        reader.first.execute { reader.second.analyze(frame()); read.countDown() }
        assertTrue(looking.await(10, TimeUnit.SECONDS))
        assertEquals("the picture is let go before the code is looked for", 1, framesClosed)
        compose.runOnUiThread { session.close() }
        assertEquals("still looking when the scanner was left", 1L, left.count)
        nothingIsHeld()
        left.countDown()
        assertTrue(read.await(10, TimeUnit.SECONDS))
        assertEquals(emptyList<PairingLink>(), links)
    }

    @Test
    fun aCameraThatAnswersAfterTheScannerIsLeftIsNeverBound() {
        late = true
        show()
        assertEquals(1, answers.size)
        back()
        compose.runOnUiThread { answers.single()(camera) }
        turn()
        assertEquals(0, camera.binds)
        nothingIsHeld()
    }

    @Test
    fun aCameraThatCannotBeBoundIsNotLeftHalfOpen() {
        camera.refuse = true
        show()
        nothingIsHeld()
        assertNotNull(compose.onNode(androidx.compose.ui.test.hasText("Kameraet kunne ikke startes.")).fetchSemanticsNode())
    }

    private companion object {
        const val LINK = "kaliv://pair?url=http%3A%2F%2F192.168.1.27%3A8080&code=A7K2-M9QX"
    }
}
