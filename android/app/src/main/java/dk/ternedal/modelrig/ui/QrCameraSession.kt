package dk.ternedal.modelrig.ui

import android.content.Context
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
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
 */
internal class QrCameraSession(
    private val main: Executor,
    private val onLink: (PairingLink) -> Unit,
    private val onError: () -> Unit,
) {
    private val frames = Executors.newSingleThreadExecutor()
    private var release: (() -> Unit)? = null
    private var started = false

    @Volatile
    private var done = false

    fun start(context: Context, source: QrCameraSource, owner: LifecycleOwner, surface: Preview.SurfaceProvider) {
        if (started || done) return
        started = true
        source(context) { camera ->
            when {
                false -> Unit
                camera == null -> onError()
                else -> bind(camera, owner, surface)
            }
        }
    }

    private fun bind(camera: QrCamera, owner: LifecycleOwner, surface: Preview.SurfaceProvider) {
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
            camera.bind(owner, preview, analysis)
        }.onFailure {
            giveBack()
            onError()
        }
    }

    /** One link ends the visit; the screen closes on it. */
    private fun found(link: PairingLink) {
        if (done) return
        close()
        onLink(link)
    }

    fun close() {
        done = true
        giveBack()
        frames.shutdown()
    }

    private fun giveBack() {
        release?.invoke()
        release = null
    }

    /**
     * Én frame: tag Y-planet, afkod, og lever KUN videre hvis teksten parser
     * som et parringslink. En fremmed QR (en billet, et wifi-netværk) er ikke
     * en fejl — den ignoreres, og skanneren kører videre.
     */
    private fun read(image: ImageProxy): PairingLink? = image.use {
        if (done) return null
        val buffer = image.planes.firstOrNull()?.buffer ?: return null
        val bytes = ByteArray(buffer.remaining())
        buffer.get(bytes)
        QrDecoder.decodeLuminance(bytes, image.width, image.height)?.let(PairingLink::parse)
    }
}
