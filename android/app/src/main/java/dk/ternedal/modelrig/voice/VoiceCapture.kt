package dk.ternedal.modelrig.voice

import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import java.io.ByteArrayOutputStream

/**
 * Kaliv Voice: microphone capture and playback for push-to-talk.
 *
 * Records 16 kHz mono PCM16 (what the rig's ASR expects) and wraps it in a WAV
 * container for upload. Plays a WAV reply back through AudioTrack.
 *
 * NOT YET TESTED ON A DEVICE. AudioRecord/AudioTrack behaviour varies across
 * OEMs and requires the RECORD_AUDIO runtime permission; this can only be
 * verified on Anders' phone. Kept deliberately small: one recorder, one player,
 * whole-utterance (no live streaming).
 */
class VoiceCapture(private val gate: MicGate = MicGate()) {
    private val sampleRate = 16000
    private var current: Take? = null

    /** The microphone stopped giving sound by itself. Called on the recording's own thread. */
    @Volatile var onLost: () -> Unit = {}

    /** Whether a recording is running now. */
    val isOpen: Boolean @Synchronized get() = current != null

    /**
     * One recording, from its microphone to its bytes. Nothing is shared with the next one, so a
     * late read can only write here, and not even here once it is [sealed].
     */
    private inner class Take(private val rec: AudioRecord, size: Int) {
        private val pcm = ByteArrayOutputStream()
        private var sealed = false
        @Volatile private var running = true
        private val reader = Thread {
            val buf = ByteArray(size)
            while (running) {
                val n = rec.read(buf, 0, buf.size)
                if (n > 0) synchronized(pcm) { if (!sealed) pcm.write(buf, 0, n) }
                if (n < 0) break
            }
            val died = running && letGo(this)
            closeMicrophone()
            // Here and nowhere else: a recorder is not released under a read that has not returned.
            rec.release()
            gate.closed(this)
            if (died) onLost()
        }

        /** The gate answers for this microphone, and for no other, until it is stopped. */
        private fun closeMicrophone() {
            // One that will not be stopped may still be open. It stays on the gate until it is released.
            if (runCatching { rec.stop() }.isSuccess) gate.closed(this)
        }

        fun begin() = reader.start()

        /** The microphone is closed when this returns; [keep] gives the last read time to come home. */
        fun end(keep: Boolean): ByteArray {
            if (!keep) seal()
            running = false
            if (keep) reader.join(300)
            closeMicrophone() // also what makes a read that hangs return
            reader.join(700)
            return seal()
        }

        private fun seal(): ByteArray = synchronized(pcm) { sealed = true; pcm.toByteArray() }
    }

    /** Whether [take] was the one that runs; it is not any more. */
    private fun letGo(take: Take): Boolean = synchronized(this) { (current === take).also { if (it) current = null } }

    private fun takeOver(): Take? = synchronized(this) { current.also { current = null } }

    /** Begin capturing from the mic. Caller must hold RECORD_AUDIO permission. */
    fun start() {
        if (isOpen) return
        val minBuf = AudioRecord.getMinBufferSize(
            sampleRate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
        ).coerceAtLeast(4096)
        val take = gate.open<Take>(close = { letGo(it); it.end(keep = false) }) {
            val rec = AudioRecord(
                MediaRecorder.AudioSource.MIC,
                sampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                minBuf,
            )
            // "Lytter" is only said with an open microphone: one that is taken or refused is let go
            // of again, and the next try starts over.
            try {
                rec.startRecording()
                check(rec.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "the microphone did not open" }
            } catch (e: Exception) {
                rec.release()
                throw e
            }
            Take(rec, minBuf).also { synchronized(this) { current = it }; it.begin() }
        }
        check(take != null) { "the app is not on screen" }
    }

    /**
     * Stop capturing and return the recording as a 16 kHz mono WAV byte array,
     * or null if nothing was captured.
     */
    fun stopToWav(): ByteArray? {
        val pcmBytes = takeOver()?.end(keep = true) ?: return null
        if (pcmBytes.isEmpty()) return null
        return wrapPcmAsWav(pcmBytes, sampleRate, channels = 1, bitsPerSample = 16)
    }

    /** Stop capturing and throw the recording away. */
    fun cancel() {
        takeOver()?.end(keep = false)
    }

    companion object {
        /** Prepend a 44-byte WAV header to raw PCM. */
        fun wrapPcmAsWav(pcm: ByteArray, sampleRate: Int, channels: Int, bitsPerSample: Int): ByteArray {
            val byteRate = sampleRate * channels * bitsPerSample / 8
            val blockAlign = channels * bitsPerSample / 8
            val dataLen = pcm.size
            val totalLen = 36 + dataLen
            val header = ByteArray(44)
            fun putStr(off: Int, s: String) { for (i in s.indices) header[off + i] = s[i].code.toByte() }
            fun putIntLE(off: Int, v: Int) {
                header[off] = (v and 0xff).toByte()
                header[off + 1] = ((v shr 8) and 0xff).toByte()
                header[off + 2] = ((v shr 16) and 0xff).toByte()
                header[off + 3] = ((v shr 24) and 0xff).toByte()
            }
            fun putShortLE(off: Int, v: Int) {
                header[off] = (v and 0xff).toByte()
                header[off + 1] = ((v shr 8) and 0xff).toByte()
            }
            putStr(0, "RIFF"); putIntLE(4, totalLen); putStr(8, "WAVE")
            putStr(12, "fmt "); putIntLE(16, 16); putShortLE(20, 1); putShortLE(22, channels)
            putIntLE(24, sampleRate); putIntLE(28, byteRate); putShortLE(32, blockAlign)
            putShortLE(34, bitsPerSample); putStr(36, "data"); putIntLE(40, dataLen)
            return header + pcm
        }

        /**
         * Play a WAV byte array (any sample rate; reads it from the header)
         * through AudioTrack. Blocks until playback finishes. Piper replies are
         * typically 22.05 kHz mono PCM16.
         */
        /**
         * Play a WAV byte array (any sample rate; reads it from the header)
         * through AudioTrack. Blocks until playback finishes. Piper replies are
         * typically 22.05 kHz mono PCM16.
         *
         * If [bargeIn] is supplied, playback is interruptible by voice: the
         * detector listens on the mic while Kaliv speaks, and playback stops
         * the moment the user starts talking.
         *
         * [stopFlag] is the manual equivalent: any thread can set it to cut
         * playback short (the stop button). Barge-in was the ONLY way out
         * until v1.13.0, and it is off by default and uncalibrated -- so
         * until now a spoken reply could not be interrupted at all.
         *
         * Returns true if playback was cut short by either route.
         *
         * Uses MODE_STREAM (not MODE_STATIC) precisely so the write loop can
         * check between chunks. MODE_STATIC hands the whole buffer to the
         * hardware and can't be stopped cleanly mid-utterance.
         */
        fun playWav(
            wav: ByteArray,
            bargeIn: BargeInDetector? = null,
            stopFlag: java.util.concurrent.atomic.AtomicBoolean? = null,
            /** The first of the sound has gone out. Never called for one that did not play. */
            onSound: () -> Unit = {},
        ): Boolean {
            if (wav.size <= 44) return false
            fun intLE(off: Int) = (wav[off].toInt() and 0xff) or
                ((wav[off + 1].toInt() and 0xff) shl 8) or
                ((wav[off + 2].toInt() and 0xff) shl 16) or
                ((wav[off + 3].toInt() and 0xff) shl 24)
            fun shortLE(off: Int) = (wav[off].toInt() and 0xff) or ((wav[off + 1].toInt() and 0xff) shl 8)
            val channels = shortLE(22)
            val rate = intLE(24)
            val chMask = if (channels >= 2) AudioFormat.CHANNEL_OUT_STEREO else AudioFormat.CHANNEL_OUT_MONO
            val pcm = wav.copyOfRange(44, wav.size)
            val minBuf = AudioTrack.getMinBufferSize(rate, chMask, AudioFormat.ENCODING_PCM_16BIT)
                .coerceAtLeast(4096)
            val track = AudioTrack(
                AudioManager.STREAM_MUSIC,
                rate, chMask, AudioFormat.ENCODING_PCM_16BIT,
                minBuf, AudioTrack.MODE_STREAM,
            )
            var interrupted = false
            try {
                track.play()
                bargeIn?.start()
                // Write in chunks so we can bail out between them. Chunk size is
                // the device's minimum buffer: small enough to react quickly,
                // large enough not to underrun.
                var off = 0
                while (off < pcm.size) {
                    if (stopFlag?.get() == true) { interrupted = true; break }
                    if (bargeIn?.triggered == true) { interrupted = true; break }
                    val n = minOf(minBuf, pcm.size - off)
                    val written = track.write(pcm, off, n)
                    if (written <= 0) break
                    if (off == 0) onSound()
                    off += written
                }
                if (!interrupted) {
                    // Let the tail drain rather than cutting the last syllable.
                    val remainingMs = 200L
                    val deadline = System.currentTimeMillis() + remainingMs
                    while (System.currentTimeMillis() < deadline) {
                        if (stopFlag?.get() == true) { interrupted = true; break }
                        if (bargeIn?.triggered == true) { interrupted = true; break }
                        Thread.sleep(20)
                    }
                }
            } finally {
                bargeIn?.stop()
                try { track.pause(); track.flush(); track.stop() } catch (_: Exception) {}
                track.release()
            }
            return interrupted
        }
    }
}

/**
 * Listens on the microphone while Kaliv is speaking and reports when the user
 * starts talking, so playback can be cut short (barge-in).
 *
 * Echo cancellation: the mic would otherwise hear Kaliv's own voice through the
 * speaker and trigger constantly. Two defences, both OS-level:
 *   1. AudioSource.VOICE_COMMUNICATION -- the source phone calls use, which
 *      asks the platform for AEC/NS/AGC.
 *   2. AcousticEchoCanceler attached to the session, when the device offers it.
 * Quality is OEM-dependent. On a headset there's no echo to cancel and this is
 * trivially reliable; on a speaker it depends on the phone's AEC. If the device
 * has no AEC, [available] is false and callers can require a headset.
 *
 * Detection is a simple energy gate with a hangover: RMS must exceed a
 * threshold for several consecutive frames, so a door slam or a click doesn't
 * cut Kaliv off mid-sentence.
 *
 * The threshold was a pure guess (1500.0) with no way to check it. Since
 * v1.15.0 it is settable, and the detector reports what it hears
 * ([lastRms], [peakRms]) so the number can be chosen from measurements:
 * speak, read the peak, set the threshold below it but above the idle floor.
 */
class BargeInDetector(
    private val sampleRate: Int = 16000,
    /** RMS above this (0..32767 scale) counts as speech. Tune from [peakRms]. */
    private val rmsThreshold: Double = 1500.0,
    /** Consecutive loud frames required before we call it speech. */
    private val framesToTrigger: Int = 3,
    /** Closes this microphone too when the app goes out of sight, and keeps it closed until it is back. */
    private val gate: MicGate = MicGate(),
) {
    /** Whether the one that listens now has heard somebody speak. */
    val triggered: Boolean get() = current?.triggered == true

    /** For the tests: runs between a frame and what is made of it. */
    internal var beforeMeasured: () -> Unit = {}

    /** RMS of the most recent frame. Live calibration readout; 0 when stopped. */
    @Volatile var lastRms: Double = 0.0
        private set

    /** Loudest frame seen since start(). Survives stop() so it can be read after. */
    @Volatile var peakRms: Double = 0.0
        private set

    /** True if the platform gave us an echo canceler. On speaker, this matters. */
    var echoCancelerEnabled = false
        private set

    @Volatile private var current: Run? = null

    /** Whether this device offers acoustic echo cancellation at all. */
    val available: Boolean
        get() = android.media.audiofx.AcousticEchoCanceler.isAvailable()

    /** One sentence's listening. As [VoiceCapture]'s recordings, it shares nothing with the next one. */
    private inner class Run(
        private val rec: AudioRecord,
        private val aec: android.media.audiofx.AcousticEchoCanceler?,
        size: Int,
    ) {
        /** What it heard is its own: a late frame can say nothing about the sentence after. */
        @Volatile var triggered = false
            private set
        @Volatile private var running = true
        private val listener = Thread {
            val buf = ShortArray(size / 2)
            var loudFrames = 0
            while (running && !triggered) {
                val n = rec.read(buf, 0, buf.size)
                if (n < 0 || !running) break
                if (n == 0) continue
                var sum = 0.0
                for (i in 0 until n) { val v = buf[i].toDouble(); sum += v * v }
                val rms = kotlin.math.sqrt(sum / n)
                beforeMeasured()
                measured(this, rms)
                if (rms > rmsThreshold) {
                    loudFrames++
                    if (loudFrames >= framesToTrigger) triggered = true
                } else {
                    loudFrames = 0
                }
            }
            closeMicrophone()
            aec?.let { runCatching { it.enabled = false; it.release() } }
            rec.release()
            gate.closed(this)
        }

        fun begin() = listener.start()

        private fun closeMicrophone() {
            // One that will not be stopped may still be open. It stays on the gate until it is released.
            if (runCatching { rec.stop() }.isSuccess) gate.closed(this)
        }

        fun end() {
            running = false
            closeMicrophone() // closed first, which also ends a read that hangs
            listener.join(300)
        }
    }

    fun start() {
        if (current != null) return
        gate.open<Run>(close = { it.end() }) { listen() }
    }

    /** The readouts are shared, so only the one that listens now may write them: asked and written in one. */
    private fun measured(by: Run, rms: Double) = synchronized(this) {
        if (current === by) {
            lastRms = rms
            if (rms > peakRms) peakRms = rms
        }
    }

    private fun listen(): Run? {
        val minBuf = AudioRecord.getMinBufferSize(
            sampleRate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
        ).coerceAtLeast(2048)
        val rec = try {
            AudioRecord(
                // VOICE_COMMUNICATION (not MIC): asks the platform for AEC/NS/AGC.
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                sampleRate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                minBuf,
            )
        } catch (_: Exception) {
            return null // no mic permission or device busy -- barge-in simply won't fire
        }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return null }
        // Taken by another app: the sentence is played all the same, it just cannot be interrupted by voice.
        if (runCatching { rec.startRecording() }.isFailure) { rec.release(); return null }
        val aec = if (!available) null else runCatching {
            android.media.audiofx.AcousticEchoCanceler.create(rec.audioSessionId)?.also {
                it.enabled = true
                echoCancelerEnabled = it.enabled
            }
        }.getOrNull()
        return Run(rec, aec, minBuf).also { synchronized(this) { current = it }; it.begin() }
    }

    fun stop() {
        val last = synchronized(this) {
            lastRms = 0.0   // peakRms deliberately survives: it IS the measurement
            current.also { current = null }
        }
        last?.end()
    }
}

/**
 * U5-V8b: no microphone is open while the app cannot be seen, whoever opened it. [hide] closes the
 * ones that are open, and none can be opened until [show]. Each opening is its own: closing one
 * never takes another off the list.
 */
class MicGate {
    private var visible = true
    private val open = LinkedHashMap<Any, () -> Unit>()

    /** Opens one with [begin] if the app can be seen, and remembers how to [close] it. Null: none was opened. */
    fun <T : Any> open(close: (T) -> Unit, begin: () -> T?): T? = synchronized(this) {
        if (!visible) return null
        begin()?.also { one -> open[one] = { close(one) } }
    }

    fun closed(one: Any) { synchronized(this) { open.remove(one) } }

    fun show() { synchronized(this) { visible = true } }

    fun hide() {
        val closers = synchronized(this) { visible = false; open.values.toList() }
        closers.forEach { it() }
    }
}
