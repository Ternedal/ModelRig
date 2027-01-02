package dk.ternedal.modelrig.ui

import android.media.AudioRecord
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import java.util.concurrent.atomic.AtomicInteger

/** A microphone that can be taken by somebody else, and that counts how many are open. */
@Implements(AudioRecord::class)
internal class Microphone {
    private var on = false

    @Suppress("unused", "TestFunctionName")
    @Implementation fun __constructor__(source: Int, rate: Int, channel: Int, format: Int, size: Int) = Unit
    @Implementation
    fun startRecording() {
        when (trouble) {
            "refused" -> throw IllegalStateException("taken")
            "silent" -> return
        }
        on = true; open.incrementAndGet()
    }
    @Implementation fun getRecordingState(): Int = if (on) AudioRecord.RECORDSTATE_RECORDING else AudioRecord.RECORDSTATE_STOPPED
    @Implementation fun stop() = off()
    @Implementation fun release() = off()
    @Implementation fun read(buffer: ByteArray, offset: Int, size: Int): Int { Thread.sleep(5); return if (on) size else 0 }
    private fun off() { if (on) { on = false; open.decrementAndGet() } }

    companion object {
        val open = AtomicInteger()
        @Volatile var trouble: String? = null
    }
}
