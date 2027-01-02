package dk.ternedal.modelrig.ui

import android.media.AudioRecord
import android.media.AudioTrack
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * A microphone that can be taken by somebody else, die on the way or answer late, and that counts
 * how many are open. What it hears is its own number, so one recording can be told from another.
 */
@Implements(AudioRecord::class)
internal class Microphone {
    @Volatile private var on = false
    private var number = 0

    @Suppress("unused", "TestFunctionName")
    @Implementation fun __constructor__(source: Int, rate: Int, channel: Int, format: Int, size: Int) { number = made.incrementAndGet() }
    @Implementation
    fun startRecording() {
        when (trouble) {
            "refused" -> throw IllegalStateException("taken")
            "silent" -> return
        }
        on = true; open.incrementAndGet(); opened.incrementAndGet()
    }
    @Implementation fun getState(): Int = AudioRecord.STATE_INITIALIZED
    @Implementation fun getAudioSessionId(): Int = 1
    @Implementation fun getRecordingState(): Int = if (on) AudioRecord.RECORDSTATE_RECORDING else AudioRecord.RECORDSTATE_STOPPED
    @Implementation fun stop() { if (number == 1) slowStop?.await(20, TimeUnit.SECONDS); check(trouble != "will not stop"); off() }
    @Implementation fun release() = off()
    @Implementation fun read(buffer: ByteArray, offset: Int, size: Int): Int {
        if (!cameLate()) {
            Thread.sleep(5)
            if (trouble == "dies" || trouble == "the first dies" && number == 1) return AudioRecord.ERROR_DEAD_OBJECT
            if (!on) return 0
        }
        buffer.fill(number.toByte(), offset, offset + size)
        return size
    }
    @Implementation fun read(buffer: ShortArray, offset: Int, size: Int): Int {
        if (!cameLate()) Thread.sleep(5)
        if (!on) return 0
        buffer.fill(if (number == loud) 20_000 else 0, offset, offset + size)
        return size
    }
    private fun cameLate(): Boolean {
        val late = lateRead?.takeIf { number == 1 } ?: return false
        reading.countDown()
        late.await(20, TimeUnit.SECONDS)
        return true
    }
    @Synchronized private fun off() { if (on) { on = false; open.decrementAndGet() } }

    companion object {
        /** Open now, and ever opened. */
        val open = AtomicInteger()
        val opened = AtomicInteger()
        private val made = AtomicInteger()
        @Volatile var trouble: String? = null
        /** The number of the one somebody speaks into while Kaliv does. */
        @Volatile var loud = 0
        /** The first microphone's read does not return before this, whatever happens to it. */
        @Volatile var lateRead: CountDownLatch? = null
        @Volatile var reading = CountDownLatch(1)
        /** The first microphone does not let itself be stopped before this. */
        @Volatile var slowStop: CountDownLatch? = null

        fun reset() {
            open.set(0); opened.set(0); made.set(0); trouble = null; loud = 0; lateRead = null; slowStop = null; reading = CountDownLatch(1)
        }
    }
}

/** A loudspeaker that only takes sound when the test lets it. */
@Implements(AudioTrack::class)
internal class Loudspeaker {
    @Suppress("unused", "TestFunctionName", "LongParameterList")
    @Implementation fun __constructor__(stream: Int, rate: Int, channel: Int, format: Int, size: Int, mode: Int) = Unit
    @Implementation fun play() = Unit
    @Implementation fun pause() = Unit
    @Implementation fun flush() = Unit
    @Implementation fun stop() = Unit
    @Implementation fun release() = Unit
    @Implementation fun write(sound: ByteArray, offset: Int, size: Int): Int {
        asked.incrementAndGet()
        while (pieces.get() <= 0) Thread.sleep(5)
        pieces.decrementAndGet()
        return size
    }

    companion object {
        /** How many pieces it still takes, and how many it was asked to. */
        val pieces = AtomicInteger()
        val asked = AtomicInteger()
        fun reset() { pieces.set(0); asked.set(0) }
    }
}
