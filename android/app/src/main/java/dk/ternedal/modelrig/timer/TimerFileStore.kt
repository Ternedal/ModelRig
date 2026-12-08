package dk.ternedal.modelrig.timer

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.nio.channels.FileChannel
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.nio.file.StandardOpenOption

/**
 * The timer state on disk with transaction semantics (#2536 review): SharedPreferences
 * may update its in-memory map even when the disk write fails, so it is not used.
 *
 * [write] writes the whole value to a temp file, fsyncs it, atomically renames it over
 * the state file, and fsyncs the DIRECTORY so the rename itself survives a power loss
 * (#2536 review). Either the rename happens or it throws and the old file is untouched.
 * Durability policy: `true` means the new value is visible and, on every filesystem that
 * supports directory fsync (ext4/f2fs on Android), durable. If the directory fsync is
 * refused, `write` still returns `true` -- the new state is already the visible state and
 * reporting failure would contradict it -- and [lastDirSyncFailed] records it.
 * [read] always reads the file -- there is no in-memory copy that could disagree with
 * the disk.
 */
class TimerFileStore(private val name: String = "kaliv_timers.json") : KalivTimers.Store {
    /** Tests only: fail after the temp file is written, before the rename -- a disk failure. */
    internal var failBeforeRename = false

    /** True when the last successful write could not fsync the directory (see the durability policy). */
    @Volatile
    var lastDirSyncFailed = false
        private set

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
            lastDirSyncFailed = !syncDirectory(target.parentFile)
            true
        } catch (_: Exception) {
            tmp.delete()
            false
        }
    }

    /** fsync a directory, so a rename in it is durable. False when the filesystem refuses. */
    private fun syncDirectory(dir: File?): Boolean {
        if (dir == null) return false
        return try {
            FileChannel.open(dir.toPath(), StandardOpenOption.READ).use { it.force(true) }
            true
        } catch (_: Exception) {
            false
        }
    }
}
