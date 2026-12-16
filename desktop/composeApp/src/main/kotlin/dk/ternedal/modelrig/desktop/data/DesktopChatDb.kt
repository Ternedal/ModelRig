package dk.ternedal.modelrig.desktop.data

import java.io.File
import java.sql.Connection
import java.sql.DriverManager
import java.sql.Statement
import dk.ternedal.modelrig.desktop.net.DesktopMediaContract
import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopRecentMediaJob

/**
 * Conversation persistence for desktop, mirroring Android's ChatDb.kt schema
 * (conversation + message tables) so the two clients are conceptually
 * interchangeable. Plain JDBC (org.xerial:sqlite-jdbc), no ORM -- matches the
 * project's SQLite-first, minimal-dependency convention. Android has SQLite
 * built in; plain JVM needs this explicit embedded driver (single file, no
 * server process, no network).
 *
 * DB file: `~/.modelrig/modelrig.db` (created on first use).
 *
 * Scope note (v0.19.3): persistence + silent resume-of-latest-conversation on
 * startup are implemented. A conversation *browser* (list/switch/delete, like
 * Android's Samtaler screen) is NOT — that's a reasonable next increment, kept
 * out to land this in a reviewable chunk.
 *
 * Concurrency note: a single JDBC `Connection` is held for the app's lifetime.
 * JDBC connections aren't inherently thread-safe, but this app only ever has
 * one send() in flight at a time (`busy` blocks new sends in the UI), and all
 * DB calls for a given send happen sequentially on one coroutine -- so this is
 * safe in practice, not because the driver guarantees it.
 *
 * Messages are written once when complete (streaming deltas are not persisted
 * per-token) -- an in-flight reply is lost on a crash; same accepted tradeoff
 * as Android.
 */
class DesktopChatDb(
    dbPath: String = defaultDbPath(),
    private val credentialProtector: CredentialProtector = WindowsDpapiCredentialProtector(),
) : AutoCloseable {

    data class ConvMeta(
        val id: Long,
        val title: String,
        val source: String,
        val model: String,
        val updatedAt: Long,
    )

    data class PresetMeta(
        val id: Long,
        val source: String,
        val name: String,
        val prompt: String,
    )

    private val conn: Connection = DriverManager.getConnection("jdbc:sqlite:$dbPath").also { c ->
        c.createStatement().use { it.execute("PRAGMA foreign_keys=ON") }
        c.createStatement().use { st ->
            st.execute(
                """CREATE TABLE IF NOT EXISTS conversation(
                     id INTEGER PRIMARY KEY AUTOINCREMENT,
                     title TEXT NOT NULL DEFAULT '',
                     source TEXT NOT NULL,
                     model TEXT NOT NULL DEFAULT '',
                     created_at INTEGER NOT NULL,
                     updated_at INTEGER NOT NULL)""",
            )
            st.execute(
                """CREATE TABLE IF NOT EXISTS message(
                     id INTEGER PRIMARY KEY AUTOINCREMENT,
                     conv_id INTEGER NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
                     role TEXT NOT NULL,
                     content TEXT NOT NULL,
                     created_at INTEGER NOT NULL)""",
            )
            st.execute("CREATE INDEX IF NOT EXISTS idx_message_conv ON message(conv_id)")
            // #2419: the media jobs an assistant message carries (see addMessage). The
            // tables have no version number, so the column is added when it is not there;
            // existing rows read back as "no jobs".
            val hasMediaJobs = st.executeQuery("PRAGMA table_info(message)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "media_jobs") found = true
                found
            }
            if (!hasMediaJobs) st.execute("ALTER TABLE message ADD COLUMN media_jobs TEXT NOT NULL DEFAULT ''")
            // #2475: the conversation's rig-facing id (see conversationRef); added the same way.
            val hasRef = st.executeQuery("PRAGMA table_info(conversation)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "ref") found = true
                found
            }
            if (!hasRef) st.execute("ALTER TABLE conversation ADD COLUMN ref TEXT")
            // U1-S4: the last rig seq this desktop has taken, and each message's client id
            // in the rig's conversation authority (see syncLocal); added the same way.
            val hasRigSeq = st.executeQuery("PRAGMA table_info(conversation)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "rig_seq") found = true
                found
            }
            if (!hasRigSeq) st.execute("ALTER TABLE conversation ADD COLUMN rig_seq INTEGER NOT NULL DEFAULT 0")
            val hasClientId = st.executeQuery("PRAGMA table_info(message)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "client_id") found = true
                found
            }
            if (!hasClientId) st.execute("ALTER TABLE message ADD COLUMN client_id TEXT")
            st.execute(
                """CREATE TABLE IF NOT EXISTS setting(
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )""",
            )
            st.executeUpdate(
                """CREATE TABLE IF NOT EXISTS preset(
                     id INTEGER PRIMARY KEY AUTOINCREMENT,
                     source TEXT NOT NULL,
                     name TEXT NOT NULL,
                     prompt TEXT NOT NULL,
                     created_at INTEGER NOT NULL)""",
            )
        }
    }

    fun newConversation(source: String, model: String, title: String): Long {
        val now = System.currentTimeMillis()
        conn.prepareStatement(
            "INSERT INTO conversation(title, source, model, created_at, updated_at, ref) VALUES (?,?,?,?,?,?)",
            Statement.RETURN_GENERATED_KEYS,
        ).use { ps ->
            ps.setString(1, title.take(48))
            ps.setString(2, source)
            ps.setString(3, model)
            ps.setLong(4, now)
            ps.setLong(5, now)
            ps.setString(6, newConversationRef())
            ps.executeUpdate()
            ps.generatedKeys.use { rs -> rs.next(); return rs.getLong(1) }
        }
    }

    /**
     * #2475: the conversation's rig-facing id -- a canonical lowercase UUID, minted once and
     * kept, sent as the tools turn's `conversation_id` so a media job records which
     * conversation asked for it. Never the local row number: Android has a conversation 5 too.
     * Rows from before get theirs here. Null only when the conversation is gone.
     */
    fun conversationRef(convId: Long): String? {
        fun read(): String? = conn.prepareStatement("SELECT ref FROM conversation WHERE id=?").use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { rs -> if (rs.next()) rs.getString(1).orEmpty() else null }
        }
        val current = read() ?: return null
        if (isConversationRef(current)) return current
        // Only fills an empty ref: a concurrent caller that won keeps its value.
        conn.prepareStatement("UPDATE conversation SET ref=? WHERE id=? AND (ref IS NULL OR ref='')").use { ps ->
            ps.setString(1, newConversationRef())
            ps.setLong(2, convId)
            ps.executeUpdate()
        }
        return read()?.takeIf { isConversationRef(it) }
    }

    private val persistLock = Any()

    /**
     * #2475: decide what [recent] adds to this conversation and save it, in one serialized
     * step -- two overlapping restores can never save the same job twice. Returns what was
     * saved (empty when nothing was missing or the conversation is gone).
     */
    fun addMissingMediaJobs(convId: Long, recent: List<DesktopRecentMediaJob>): List<DesktopMediaJobRef> =
        synchronized(persistLock) {
            val ref = conversationRef(convId) ?: return emptyList()
            val missing = DesktopMediaContract.missingFor(recent, ref, mediaJobIds(convId))
            if (missing.isNotEmpty()) addMessageLocked(convId, "assistant", "", DesktopMediaContract.encodeRefs(missing))
            missing
        }

    /** Every media job id this conversation already shows (any message). */
    fun mediaJobIds(convId: Long): Set<String> =
        loadMessages(convId).flatMap { row -> DesktopMediaContract.decodeRefs(row.mediaJobs).map { it.jobId } }.toSet()

    fun updateConversationRoute(convId: Long, source: String, model: String) {
        conn.prepareStatement("UPDATE conversation SET source=?, model=? WHERE id=?").use { ps ->
            ps.setString(1, source)
            ps.setString(2, model)
            ps.setLong(3, convId)
            ps.executeUpdate()
        }
    }

    /**
     * [mediaJobs] is the stored form of the picture/clip jobs the message carries
     * (`DesktopMediaContract.encodeRefs`): job ids only, never a prompt. Empty for
     * every message that queued nothing.
     */
    /**
     * #2475 invariant: a media job appears at most once per conversation. Every write
     * that carries media -- an ordinary turn, a card, a restore -- goes through [persistLock]
     * and drops the jobs the conversation already shows, so a turn and a restore that
     * overlap can never save the same job twice, whichever writes first. A message that
     * would then carry neither text nor media is not written.
     */
    fun addMessage(convId: Long, role: String, content: String, mediaJobs: String = "", clientId: String? = null) =
        synchronized(persistLock) { addMessageLocked(convId, role, content, mediaJobs, clientId) }

    private fun addMessageLocked(convId: Long, role: String, content: String, mediaJobs: String, clientId: String? = null) {
        val media = if (mediaJobs.isEmpty()) "" else {
            val known = mediaJobIds(convId)
            val fresh = DesktopMediaContract.decodeRefs(mediaJobs).filter { it.jobId !in known }
            if (fresh.isEmpty() && content.isEmpty()) return
            DesktopMediaContract.encodeRefs(fresh)
        }
        val now = System.currentTimeMillis()
        // Guard against a race: if the conversation was deleted between the send
        // starting and the reply finalizing, inserting would throw a FOREIGN KEY
        // constraint and crash the app. Skip silently instead -- the conversation
        // is gone, so its messages have nowhere to live anyway.
        conn.prepareStatement("SELECT 1 FROM conversation WHERE id=?").use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { if (!it.next()) return }
        }
        conn.prepareStatement("INSERT INTO message(conv_id, role, content, created_at, media_jobs, client_id) VALUES (?,?,?,?,?,?)").use { ps ->
            ps.setLong(1, convId); ps.setString(2, role); ps.setString(3, content); ps.setLong(4, now)
            ps.setString(5, media)
            ps.setString(6, clientId?.takeIf { isConversationRef(it) })
            ps.executeUpdate()
        }
        conn.prepareStatement("UPDATE conversation SET updated_at=? WHERE id=?").use { ps ->
            ps.setLong(1, now); ps.setLong(2, convId); ps.executeUpdate()
        }
    }

    // Data class instead of Pair so existing two-way destructures
    // `(role, content)` keep compiling while the UI can also read the
    // timestamp for the guide's identity row ("Kaliv · 14:32").
    data class MsgRow(val role: String, val content: String, val at: Long, val mediaJobs: String = "")

    /** U1-S4: this database as the desktop's side of [dk.ternedal.modelrig.desktop.ConversationSync]. */
    fun syncLocal(): dk.ternedal.modelrig.desktop.ConversationSync.Local = object : dk.ternedal.modelrig.desktop.ConversationSync.Local {
        override fun byRef(ref: String): Long? =
            conn.prepareStatement("SELECT id FROM conversation WHERE ref=?").use { ps ->
                ps.setString(1, ref); ps.executeQuery().use { if (it.next()) it.getLong(1) else null }
            }

        override fun create(ref: String, title: String, source: String, model: String): Long {
            require(isConversationRef(ref)) { "not a conversation ref" }
            val now = System.currentTimeMillis()
            return synchronized(persistLock) {
                conn.prepareStatement(
                    "INSERT INTO conversation(title, source, model, created_at, updated_at, ref) VALUES (?,?,?,?,?,?)",
                    java.sql.Statement.RETURN_GENERATED_KEYS,
                ).use { ps ->
                    ps.setString(1, title.take(48)); ps.setString(2, source); ps.setString(3, model)
                    ps.setLong(4, now); ps.setLong(5, now); ps.setString(6, ref)
                    ps.executeUpdate()
                    ps.generatedKeys.use { it.next(); it.getLong(1) }
                }
            }
        }

        override fun clientIds(convId: Long): Set<String> =
            conn.prepareStatement("SELECT client_id FROM message WHERE conv_id=? AND client_id IS NOT NULL AND client_id<>''").use { ps ->
                ps.setLong(1, convId)
                ps.executeQuery().use { rs -> buildSet { while (rs.next()) add(rs.getString(1)) } }
            }

        override fun rigSeq(convId: Long): Long =
            conn.prepareStatement("SELECT rig_seq FROM conversation WHERE id=?").use { ps ->
                ps.setLong(1, convId); ps.executeQuery().use { if (it.next()) it.getLong(1) else 0L }
            }

        override fun addFromRig(convId: Long, messages: List<dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteMessage>, lastSeq: Long) {
            synchronized(persistLock) {
                val auto = conn.autoCommit
                conn.autoCommit = false
                try {
                    val now = System.currentTimeMillis()
                    conn.prepareStatement("INSERT INTO message(conv_id, role, content, created_at, media_jobs, client_id) VALUES (?,?,?,?,'',?)").use { ps ->
                        for (m in messages) {
                            ps.setLong(1, convId); ps.setString(2, m.role); ps.setString(3, m.content); ps.setLong(4, now)
                            ps.setString(5, m.clientMessageId)
                            ps.executeUpdate()
                        }
                    }
                    // Never backwards: an older page applied late does not undo a newer one.
                    conn.prepareStatement(
                        "UPDATE conversation SET rig_seq=MAX(rig_seq, ?)" + (if (messages.isEmpty()) "" else ", updated_at=?") + " WHERE id=?",
                    ).use { ps ->
                        ps.setLong(1, lastSeq)
                        if (messages.isEmpty()) ps.setLong(2, convId) else { ps.setLong(2, now); ps.setLong(3, convId) }
                        ps.executeUpdate()
                    }
                    conn.commit()
                } catch (e: Exception) {
                    conn.rollback()
                    throw e
                } finally {
                    conn.autoCommit = auto
                }
            }
        }
    }

    fun loadMessages(convId: Long): List<MsgRow> {
        val out = mutableListOf<MsgRow>()
        conn.prepareStatement("SELECT role, content, created_at, media_jobs FROM message WHERE conv_id=? ORDER BY id ASC").use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { rs ->
                while (rs.next()) out.add(MsgRow(rs.getString(1), rs.getString(2), rs.getLong(3), rs.getString(4).orEmpty()))
            }
        }
        return out
    }

    fun listConversations(): List<ConvMeta> {
        val out = mutableListOf<ConvMeta>()
        conn.createStatement().use { st ->
            st.executeQuery(
                "SELECT id, title, source, model, updated_at FROM conversation ORDER BY updated_at DESC",
            ).use { rs ->
                while (rs.next()) {
                    out.add(ConvMeta(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getLong(5)))
                }
            }
        }
        return out
    }

    fun latestConversationId(): Long? {
        conn.createStatement().use { st ->
            st.executeQuery("SELECT id FROM conversation ORDER BY updated_at DESC LIMIT 1").use { rs ->
                return if (rs.next()) rs.getLong(1) else null
            }
        }
    }

    fun conversationMeta(convId: Long): ConvMeta? {
        conn.prepareStatement(
            "SELECT id, title, source, model, updated_at FROM conversation WHERE id=?",
        ).use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { rs ->
                return if (rs.next()) {
                    ConvMeta(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getLong(5))
                } else null
            }
        }
    }

    fun deleteConversation(convId: Long) {
        conn.prepareStatement("DELETE FROM conversation WHERE id=?").use { ps ->
            ps.setLong(1, convId); ps.executeUpdate()
        }
    }

    // Rename a conversation's title. Mirrors Android's ChatDb.renameConversation
    // (UPDATE conversation SET title=? WHERE id=?). Title is trimmed by the
    // caller; an empty title is allowed (the list falls back to "(uden titel)").
    fun renameConversation(convId: Long, newTitle: String) {
        conn.prepareStatement("UPDATE conversation SET title=? WHERE id=?").use { ps ->
            ps.setString(1, newTitle); ps.setLong(2, convId); ps.executeUpdate()
        }
    }

    // Render a conversation as readable markdown for export (desktop has no
    // Android share-sheet -- the panel writes this to a .md file / clipboard).
    // Same shape as Android's share text: "# <title>" then alternating
    // "**Du:**" / "**Model:**" blocks.
    fun conversationAsMarkdown(convId: Long): String {
        val meta = conversationMeta(convId)
        val title = meta?.title?.ifBlank { "Samtale" } ?: "Samtale"
        val sb = StringBuilder("# $title\n\n")
        loadMessages(convId).forEach { (role, content) ->
            val who = if (role == "user") "**Du:**" else "**Model:**"
            sb.append(who).append('\n').append(content).append("\n\n")
        }
        return sb.toString().trimEnd() + "\n"
    }

    // ---- presets (saved system instructions per source, for quick-switch) ----

    fun savePreset(source: String, name: String, prompt: String): Long {
        conn.prepareStatement(
            "INSERT INTO preset(source, name, prompt, created_at) VALUES (?,?,?,?)",
            Statement.RETURN_GENERATED_KEYS,
        ).use { ps ->
            ps.setString(1, source); ps.setString(2, name.take(40)); ps.setString(3, prompt)
            ps.setLong(4, System.currentTimeMillis())
            ps.executeUpdate()
            ps.generatedKeys.use { rs -> rs.next(); return rs.getLong(1) }
        }
    }

    fun listPresets(source: String): List<PresetMeta> {
        val out = mutableListOf<PresetMeta>()
        conn.prepareStatement("SELECT id, source, name, prompt FROM preset WHERE source=? ORDER BY created_at DESC").use { ps ->
            ps.setString(1, source)
            ps.executeQuery().use { rs ->
                while (rs.next()) out.add(PresetMeta(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4)))
            }
        }
        return out
    }

    fun deletePreset(id: Long) {
        conn.prepareStatement("DELETE FROM preset WHERE id=?").use { ps ->
            ps.setLong(1, id); ps.executeUpdate()
        }
    }

    companion object {
        private val CREDENTIAL_SETTING_KEYS = setOf("deviceToken", "cloudKey")
        private const val ACTIVE_TASK_RUN_ID_SETTING = "agent3TaskActiveRunId"
        private const val ACTIVE_TASK_START_RECOVERY_PLAN_ID_SETTING = "agent3TaskPendingStartPlanId"
        private const val TASK_REVISION_FLOOR_SETTING = "agent3TaskRevisionFloor"
        private const val DEFAULT_LOCAL_URL = "http://127.0.0.1:8080"

        private val CONVERSATION_REF = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

        fun isConversationRef(value: String?): Boolean = value != null && CONVERSATION_REF.matches(value)

        /** A fresh conversation ref: canonical lowercase UUID. */
        fun newConversationRef(): String = java.util.UUID.randomUUID().toString().lowercase()

        internal fun taskRunReferenceStorageKey(baseUrl: String): String =
            "$ACTIVE_TASK_RUN_ID_SETTING:${baseUrl.trim().trimEnd('/')}"

        internal fun taskRevisionFloorStorageKey(baseUrl: String): String =
            "$TASK_REVISION_FLOOR_SETTING:${baseUrl.trim().trimEnd('/')}"

        internal fun taskStartRecoveryStorageKey(baseUrl: String?): String? =
            baseUrl
                ?.trim()
                ?.trimEnd('/')
                ?.takeIf { it.isNotEmpty() }
                ?.let { "$ACTIVE_TASK_START_RECOVERY_PLAN_ID_SETTING:$it" }

        fun defaultDbPath(): String {
            val dir = File(System.getProperty("user.home"), ".modelrig")
            if (!dir.exists()) dir.mkdirs()
            return File(dir, "modelrig.db").absolutePath
        }
    }

    /**
     * Persisted UI/connection settings (v1.35.0 desktop love): the app used to
     * forget EVERYTHING between launches (env vars or retyping).
     *
     * `deviceToken` and `cloudKey` deliberately stay behind this same API so all
     * existing desktop and developer surfaces are covered. For those two keys,
     * writes are DPAPI-protected and reads decrypt. A legacy non-empty plaintext
     * value is encrypted in-place before it is returned. An unknown/corrupt
     * Kaliv credential envelope fails closed and is never returned as plaintext.
     * The read-only task run reference uses the same API but is physically scoped
     * by active rig URL, so an id from one rig is never offered to another rig.
     */
    fun getSetting(key: String): String? {
        val storageKey = storageKey(key)
        val raw = getRawSetting(storageKey) ?: return null
        if (key !in CREDENTIAL_SETTING_KEYS || raw.isEmpty()) return raw

        return when {
            credentialProtector.isProtected(raw) -> credentialProtector.unprotect(raw)
            raw.startsWith(CREDENTIAL_ENVELOPE_FAMILY_PREFIX) ->
                throw CredentialProtectionException("Unsupported desktop credential envelope")
            else -> {
                // One-time migration of databases written before DPAPI support.
                // Encryption must succeed before the plaintext is returned.
                putRawSetting(key, protectCredential(raw))
                raw
            }
        }
    }

    fun putSetting(key: String, value: String) {
        val stored = if (key in CREDENTIAL_SETTING_KEYS && value.isNotEmpty()) {
            protectCredential(value)
        } else {
            value
        }
        putRawSetting(storageKey(key), stored)
    }

    private fun storageKey(key: String): String {
        if (key != ACTIVE_TASK_RUN_ID_SETTING &&
            key != ACTIVE_TASK_START_RECOVERY_PLAN_ID_SETTING &&
            key != TASK_REVISION_FLOOR_SETTING
        ) return key
        val activeRig = System.getenv("MODELRIG_AGENT3_URL")?.takeIf { it.isNotBlank() }
            ?: System.getenv("MODELRIG_LOCAL_URL")?.takeIf { it.isNotBlank() }
            ?: getRawSetting("localUrl")?.takeIf { it.isNotBlank() }
            ?: DEFAULT_LOCAL_URL
        return if (key == ACTIVE_TASK_RUN_ID_SETTING) {
            taskRunReferenceStorageKey(activeRig)
        } else if (key == TASK_REVISION_FLOOR_SETTING) {
            taskRevisionFloorStorageKey(activeRig)
        } else {
            requireNotNull(taskStartRecoveryStorageKey(activeRig))
        }
    }

    private fun protectCredential(value: String): String {
        val protected = credentialProtector.protect(value)
        if (!credentialProtector.isProtected(protected)) {
            throw CredentialProtectionException("Credential protector returned an invalid envelope")
        }
        return protected
    }

    private fun getRawSetting(key: String): String? = conn.prepareStatement(
        "SELECT value FROM setting WHERE key = ?",
    ).use { st ->
        st.setString(1, key)
        st.executeQuery().use { rs -> if (rs.next()) rs.getString(1) else null }
    }

    private fun putRawSetting(key: String, value: String) {
        conn.prepareStatement(
            "INSERT INTO setting(key, value) VALUES(?, ?) " +
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ).use { st ->
            st.setString(1, key); st.setString(2, value); st.executeUpdate()
        }
    }

    override fun close() {
        conn.close()
    }
}
