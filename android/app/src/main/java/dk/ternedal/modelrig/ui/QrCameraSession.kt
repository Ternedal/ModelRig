package dk.ternedal.modelrig.ui

import android.content.Context
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import dk.ternedal.modelrig.net.PairingLink
import dk.ternedal.modelrig.net.QrDecoder
import java.util.concurrent.Executor
import java.util.concurrent.Executors

/** What the scanner asks of the camera. A test answers instead of CameraX. */
internal interface QrCamera {
    fun analyze(analysis: ImageAnalysis, executor: Executor, analyzer: ImageAnalysis.Analyzer)
    fun stopAnalyzing(analysis: ImageAnalysis)
    fun bind(owner: LifecycleOwner, preview: Preview, analysis: ImageAnalysis)
    fun unbind(preview: Preview, analysis: ImageAnalysis)
}

/** Gives the camera later, on the main thread; null when there is none. */
internal typealias QrCameraSource = (Context, (QrCamera?) -> Unit) -> Unit

internal val CameraXSource: QrCameraSource = { context, ready ->
    val future = ProcessCameraProvider.getInstance(context)
    future.addListener({
        ready(runCatching { future.get() }.getOrNull()?.let(::CameraXCamera))
    }, ContextCompat.getMainExecutor(context))
}

private class CameraXCamera(private val provider: ProcessCameraProvider) : QrCamera {
    override fun analyze(analysis: ImageAnalysis, executor: Executor, analyzer: ImageAnalysis.Analyzer) =
        analysis.setAnalyzer(executor, analyzer)

    override fun stopAnalyzing(analysis: ImageAnalysis) = analysis.clearAnalyzer()

    override fun bind(owner: LifecycleOwner, preview: Preview, analysis: ImageAnalysis) {
        provider.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
    }

    override fun unbind(preview: Preview, analysis: ImageAnalysis) = provider.unbind(preview, analysis)
}

/**
 * The camera for ONE visit to the scanner. CameraX binds to the activity, and the activity lives on
 * when the scanner is left, also when the screen is turned. So the visit itself gives the camera
 * back in [close]. After that nothing is bound, however late the camera answers, and a frame that was
 * being read finds nothing. Everything but reading a frame happens on the main thread.
 *
 * A frame's picture is only valid while its use case is bound. So [close] first waits for the one
 * picture that may be being copied ([picture]); reading the code happens afterwards, on the copy.
 *
 * [close] is the ONLY way the camera is given back. CameraX lets go by itself when the lifecycle it is
 * bound to ends, so it is bound to the visit's own ([visit]). That follows the activity in and out of
 * the background, but ends in [close], also when the activity does.
 */
internal class QrCameraSession(
    private val main: Executor,
    private val onLink: (PairingLink) -> Unit,
    private val onError: () -> Unit,
    private val decode: (ByteArray, Int, Int) -> String? = QrDecoder::decodeLuminance,
) {
    private val frames = Executors.newSingleThreadExecutor()
    private var release: (() -> Unit)? = null
    private var started = false
    private var activity: LifecycleOwner? = null
    private var unfollow: (() -> Unit)? = null

    private val visit = object : LifecycleOwner {
        val registry = LifecycleRegistry(this)
        override val lifecycle: Lifecycle get() = registry
    }

    /** Held while a picture is copied and closed, never while a code is looked for. */
    private val picture = Any()

    @Volatile
    private var done = false

    fun start(context: Context, source: QrCameraSource, owner: LifecycleOwner, surface: Preview.SurfaceProvider) {
        if (started || done) return
        started = true
        follow(owner.lifecycle)
        source(context) { camera ->
            when {
                done -> Unit
                camera == null -> onError()
                else -> { activity = owner; bind(camera, surface) }
            }
        }
    }

    private fun follow(activity: Lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_DESTROY) close() else if (!done) visit.registry.handleLifecycleEvent(event)
        }
        unfollow = { activity.removeObserver(observer) }
        activity.addObserver(observer)
    }

    private fun bind(camera: QrCamera, surface: Preview.SurfaceProvider) {
        val preview = Preview.Builder().build().also { it.surfaceProvider = surface }
        val analysis = ImageAnalysis.Builder()
            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
            .build()
        release = {
            runCatching { camera.stopAnalyzing(analysis) }
            runCatching { camera.unbind(preview, analysis) }
        }
        runCatching {
            camera.analyze(analysis, frames) { image -> read(image)?.let { link -> main.execute { found(link) } } }
            camera.bind(activity!!, preview, analysis)
        }.onFailure {
            release?.invoke()
            release = null
            onError()
        }
    }

    /** One link ends the visit; the screen closes on it. */
    private fun found(link: PairingLink) {
        if (done) return
        close()
        onLink(link)
    }

    /** No picture is touched after this has the lock, so the camera can be given back. */
    fun close() {
        synchronized(picture) { done = true }
        release?.invoke()
        release = null
        unfollow?.invoke()
        unfollow = null
        // CameraX forgets the visit when its lifecycle ends; by now there is nothing left bound.
        if (visit.registry.currentState.isAtLeast(Lifecycle.State.CREATED)) {
            visit.registry.handleLifecycleEvent(Lifecycle.Event.ON_DESTROY)
        }
        frames.shutdown()
    }

    /**
     * Én frame: tag Y-planet, afkod, og lever KUN videre hvis teksten parser
     * som et parringslink. En fremmed QR (en billet, et wifi-netværk) er ikke
     * en fejl — den ignoreres, og skanneren kører videre.
     */
    private fun read(image: ImageProxy): PairingLink? {
        val frame = synchronized(picture) { image.use { if (done) null else copy(it) } } ?: return null
        return decode(frame.bytes, frame.width, frame.height)?.let(PairingLink::parse)
    }

    private class Frame(val bytes: ByteArray, val width: Int, val height: Int)

    private fun copy(image: ImageProxy): Frame? {
        val buffer = image.planes.firstOrNull()?.buffer ?: return null
        return Frame(ByteArray(buffer.remaining()).also(buffer::get), image.width, image.height)
    }
}
