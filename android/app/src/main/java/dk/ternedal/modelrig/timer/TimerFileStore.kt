package dk.ternedal.modelrig.timer

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/**
 * The timer state on disk with transaction semantics (#2536 review): SharedPreferences
 * may update its in-memory map even when the disk write fails, so it is not used.
 *
 * [write] writes the whole value to a temp file, fsyncs it, and atomically renames it
 * over the state file. Either the rename happens and the new value is durable, or it
 * throws and the old file is untouched. [read] always reads the file -- there is no
 * in-memory copy that could disagree with the disk.
 */
class TimerFileStore(private val name: String = "kaliv_timers.json") : KalivTimers.Store {
    /** Tests only: fail after the temp file is written, before the rename -- a disk failure. */
    internal var failBeforeRename = false

    private fun file(app: Context) = File(app.filesDir, name)

    override fun read(app: Context): String? {
        val f = file(app)
        return if (f.isFile) f.readText(Charsets.UTF_8) else null
    }

    override fun write(app: Context, value: String): Boolean {
        val target = file(app)
        val tmp = File(target.parentFile, "$name.tmp")
        return try {
            FileOutputStream(tmp).use { out ->
                out.write(value.toByteArray(Charsets.UTF_8))
                out.fd.sync()
            }
            if (failBeforeRename) throw IOException("injected disk failure")
            Files.move(tmp.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            true
        } catch (_: Exception) {
            tmp.delete()
            false
        }
    }
}
