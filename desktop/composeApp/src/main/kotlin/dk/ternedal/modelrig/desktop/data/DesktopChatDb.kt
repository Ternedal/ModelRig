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
        /** U1-S3c-2: when the rig reported it deleted; null while it is not. Kept, read-only. */
        val rigDeletedAt: Long? = null,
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
            // U1-S4 (as Android after #2610): a reply saved incomplete gives way to the rig's,
            // and the rig a conversation is bound to (a hash of its token, never the token).
            val hasProvisional = st.executeQuery("PRAGMA table_info(message)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "provisional") found = true
                found
            }
            if (!hasProvisional) st.execute("ALTER TABLE message ADD COLUMN provisional INTEGER NOT NULL DEFAULT 0")
            // U1-S3c-4 rev. 2 (P2.1a): whether a user message may be sent again. Set on messages stored
            // from here on and taken away before an unrecorded tool turn is sent. Messages from
            // before the column stay 0: how they were sent is not known, so they are never retried.
            val hasRepeatable = st.executeQuery("PRAGMA table_info(message)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "repeatable") found = true
                found
            }
            if (!hasRepeatable) st.execute("ALTER TABLE message ADD COLUMN repeatable INTEGER NOT NULL DEFAULT 0")
            val hasRigKey = st.executeQuery("PRAGMA table_info(conversation)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "rig_key") found = true
                found
            }
            if (!hasRigKey) st.execute("ALTER TABLE conversation ADD COLUMN rig_key TEXT")
            // U1-S3c-2: a conversation the rig reported deleted is kept, read-only (Anders 17/12).
            val hasRigDeleted = st.executeQuery("PRAGMA table_info(conversation)").use { rs ->
                var found = false
                while (rs.next()) if (rs.getString("name") == "rig_deleted_at") found = true
                found
            }
            if (!hasRigDeleted) st.execute("ALTER TABLE conversation ADD COLUMN rig_deleted_at INTEGER")
            // What the user removed here (Anders 24/12: "slet" also means on the rig). Only the
            // rig's id, kept for good: a sync that meets it on a rig deletes it there.
            st.execute("CREATE TABLE IF NOT EXISTS removed_conversation(ref TEXT PRIMARY KEY)")
            // One row per client id per conversation, one conversation per rig id. Best effort
            // on an existing file that already holds duplicates: the transactional re-check in
            // applyFromRig holds either way.
            runCatching {
                st.execute("CREATE UNIQUE INDEX IF NOT EXISTS message_conv_client ON message(conv_id, client_id) WHERE client_id IS NOT NULL AND client_id <> ''")
            }
            runCatching {
                st.execute("CREATE UNIQUE INDEX IF NOT EXISTS conversation_ref_unique ON conversation(ref) WHERE ref IS NOT NULL AND ref <> ''")
            }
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
        return synchronized(persistLock) {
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
    }

    /**
     * #2475: the conversation's rig-facing id -- a canonical lowercase UUID, minted once and
     * kept, sent as the tools turn's `conversation_id` so a media job records which
     * conversation asked for it. Never the local row number: Android has a conversation 5 too.
     * Rows from before get theirs here. Null only when the conversation is gone.
     */
    fun conversationRef(convId: Long): String? {
        return synchronized(persistLock) {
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
            // U1-S3c-2: nothing is saved to a conversation deleted on the rig.
            if (missing.isNotEmpty() && !addMessageLocked(convId, "assistant", "", DesktopMediaContract.encodeRefs(missing))) {
                return emptyList()
            }
            missing
        }

    /** Every media job id this conversation already shows (any message). */
    fun mediaJobIds(convId: Long): Set<String> = synchronized(persistLock) {
        loadMessages(convId).flatMap { row -> DesktopMediaContract.decodeRefs(row.mediaJobs).map { it.jobId } }.toSet()
    }

    fun updateConversationRoute(convId: Long, source: String, model: String) {
        return synchronized(persistLock) {
            conn.prepareStatement("UPDATE conversation SET source=?, model=? WHERE id=? AND rig_deleted_at IS NULL").use { ps ->
                ps.setString(1, source)
                ps.setString(2, model)
                ps.setLong(3, convId)
                ps.executeUpdate()
            }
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
    /**
     * Whether the message is in the conversation now (U1-S3c-2): false when the conversation
     * is gone or deleted on the rig (read-only), or the row could not be stored.
     */
    fun addMessage(
        convId: Long, role: String, content: String, mediaJobs: String = "", clientId: String? = null,
        provisional: Boolean = false,
    ): Boolean = synchronized(persistLock) { addMessageLocked(convId, role, content, mediaJobs, clientId, provisional) }

    /**
     * P2.1 on #2685: takes [markNotRepeatable] back for a message whose first send never left this
     * pc. Only for that: a turn that may have reached the rig keeps its mark.
     */
    fun undoNotRepeatable(convId: Long, clientId: String): Boolean = synchronized(persistLock) {
        conn.prepareStatement("UPDATE message SET repeatable=1 WHERE conv_id=? AND client_id=? AND role='user'").use { ps ->
            ps.setLong(1, convId); ps.setString(2, clientId); ps.executeUpdate() == 1
        }
    }

    /** Whether [convId] is here and not read-only: what a refused save is told apart by. */
    fun takesMessages(convId: Long): Boolean = synchronized(persistLock) {
        conn.prepareStatement("SELECT 1 FROM conversation WHERE id=? AND rig_deleted_at IS NULL").use { ps ->
            ps.setLong(1, convId); ps.executeQuery().use { it.next() }
        }
    }

    /**
     * U1-S3c-4 (P2.1): a user message about to be sent as an unrecorded tool turn is marked as
     * never to be sent again. False when no such row is there, or the conversation is read-only
     * (rev. 2, P2.1b: read under the same lock as the write).
     */
    fun markNotRepeatable(convId: Long, clientId: String): Boolean = synchronized(persistLock) {
        conn.prepareStatement(
            "UPDATE message SET repeatable=0 WHERE conv_id=? AND client_id=? AND role='user' " +
                "AND EXISTS (SELECT 1 FROM conversation WHERE id=? AND rig_deleted_at IS NULL)",
        ).use { ps ->
            ps.setLong(1, convId); ps.setString(2, clientId); ps.setLong(3, convId); ps.executeUpdate() == 1
        }
    }

    /**
     * U1-S3f-2 (as Android, #2649 rev. 2): a finished tool turn's reply row ([replyText] null:
     * none) and this device's [note] under it, in one transaction: both or neither.
     */
    fun addReplyAndNote(
        convId: Long, replyText: String?, mediaJobs: String, clientId: String?, provisional: Boolean, note: String?,
    ): Boolean = synchronized(persistLock) {
        val auto = conn.autoCommit
        conn.autoCommit = false
        try {
            val ok = (replyText == null || addMessageLocked(convId, "assistant", replyText, mediaJobs, clientId, provisional)) &&
                (note == null || addMessageLocked(convId, "assistant", note, "", null, false))
            if (ok) conn.commit() else conn.rollback()
            ok
        } catch (e: Exception) {
            conn.rollback()
            throw e
        } finally {
            conn.autoCommit = auto
        }
    }

    private fun addMessageLocked(
        convId: Long, role: String, content: String, mediaJobs: String, clientId: String? = null,
        provisional: Boolean = false,
    ): Boolean {
        // If the conversation was deleted between the send starting and the reply finalizing,
        // inserting would break a FOREIGN KEY: skip instead. U1-S3c-2: a conversation deleted
        // on the rig is read-only -- nothing is written to it, also by a turn under way when
        // it was marked (the mark and this check both run under persistLock).
        conn.prepareStatement("SELECT 1 FROM conversation WHERE id=? AND rig_deleted_at IS NULL").use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { if (!it.next()) return false }
        }
        val media = if (mediaJobs.isEmpty()) "" else {
            val known = mediaJobIds(convId)
            val fresh = DesktopMediaContract.decodeRefs(mediaJobs).filter { it.jobId !in known }
            if (fresh.isEmpty() && content.isEmpty()) return true // nothing new: already there
            DesktopMediaContract.encodeRefs(fresh)
        }
        // U1-S4: a message the rig already gave under this id is not a second row. Its text
        // and complete state stay the rig's; media refs this save holds that the
        // conversation does not show yet are added to it.
        val id = clientId?.takeIf { isConversationRef(it) }
        if (id != null) {
            val present = conn.prepareStatement("SELECT id, media_jobs FROM message WHERE conv_id=? AND client_id=?").use { ps ->
                ps.setLong(1, convId); ps.setString(2, id)
                ps.executeQuery().use { if (it.next()) it.getLong(1) to it.getString(2).orEmpty() else null }
            }
            if (present != null) {
                if (media.isNotEmpty()) {
                    val merged = DesktopMediaContract.encodeRefs(
                        DesktopMediaContract.decodeRefs(present.second) + DesktopMediaContract.decodeRefs(media),
                    )
                    conn.prepareStatement("UPDATE message SET media_jobs=? WHERE id=?").use { ps ->
                        ps.setString(1, merged); ps.setLong(2, present.first); ps.executeUpdate()
                    }
                }
                return true // already there
            }
        }
        val now = System.currentTimeMillis()
        val stored = conn.prepareStatement("INSERT INTO message(conv_id, role, content, created_at, media_jobs, client_id, provisional, repeatable) VALUES (?,?,?,?,?,?,?,?)").use { ps ->
            ps.setLong(1, convId); ps.setString(2, role); ps.setString(3, content); ps.setLong(4, now)
            ps.setString(5, media)
            ps.setString(6, id)
            ps.setInt(7, if (provisional) PROVISIONAL_TEXT_ONLY else 0)
            ps.setInt(8, if (role == "user" && id != null) 1 else 0)
            ps.executeUpdate() == 1
        }
        if (!stored) return false
        // The row is stored: the message is in the conversation. Moving the conversation up the
        // list is secondary; if that fails the message is still taken.
        try {
            conn.prepareStatement("UPDATE conversation SET updated_at=? WHERE id=?").use { ps ->
                ps.setLong(1, now); ps.setLong(2, convId); ps.executeUpdate()
            }
        } catch (_: java.sql.SQLException) {
        }
        return true
    }

    // Data class instead of Pair so existing two-way destructures
    // `(role, content)` keep compiling while the UI can also read the
    // timestamp for the guide's identity row ("Kaliv · 14:32").
    data class MsgRow(val role: String, val content: String, val at: Long, val mediaJobs: String = "", val clientId: String? = null,
        // U1-S3c-4 rev. 2 (P2.2a): how an interrupted reply was saved (0: not interrupted).
        val provisional: Int = 0,
        // U1-S3c-4 rev. 2 (P2.1a): a user message that may be sent again under [clientId].
        val repeatable: Boolean = false)

    /**
     * U1-S4: binds an unbound conversation to [rigKey] and says whether it is that rig's.
     * False for a conversation bound to another rig, or gone.
     */
    fun bindRig(convId: Long, rigKey: String): Boolean = synchronized(persistLock) {
        conn.prepareStatement("UPDATE conversation SET rig_key=? WHERE id=? AND rig_key IS NULL AND rig_deleted_at IS NULL").use { ps ->
            ps.setString(1, rigKey); ps.setLong(2, convId); ps.executeUpdate()
        }
        // U1-S3c-2: a conversation deleted on the rig is no rig's to take a turn for.
        conn.prepareStatement("SELECT rig_key, rig_deleted_at FROM conversation WHERE id=?").use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { it.next() && it.getString(1) == rigKey && it.getObject(2) == null }
        }
    }

    /** U1-S3c-2: whether the rig reported this conversation deleted (read-only here). */
    fun isRigDeleted(convId: Long?): Boolean = convId != null && synchronized(persistLock) {
        conn.prepareStatement("SELECT rig_deleted_at FROM conversation WHERE id=?").use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { it.next() && it.getObject(1) != null }
        }
    }

    /**
     * U1-S3c-2: a turn on this conversation was answered 410 by the rig it is bound to, and
     * the rig's own read confirmed it. True if it marked it now.
     */
    fun markRigDeleted(convId: Long, rigKey: String): Boolean = synchronized(persistLock) {
        conn.prepareStatement("UPDATE conversation SET rig_deleted_at=? WHERE id=? AND rig_key=? AND rig_deleted_at IS NULL").use { ps ->
            ps.setLong(1, System.currentTimeMillis()); ps.setLong(2, convId); ps.setString(3, rigKey)
            ps.executeUpdate() > 0
        }
    }

    /** U1-S4: this conversation's binding to a rig. */
    fun bindingOf(convId: Long): dk.ternedal.modelrig.desktop.ConversationRecording.Binding = synchronized(persistLock) {
        conn.prepareStatement("SELECT rig_key, rig_deleted_at FROM conversation WHERE id=?").use { ps ->
            ps.setLong(1, convId)
            ps.executeQuery().use { rs ->
                when {
                    !rs.next() -> dk.ternedal.modelrig.desktop.ConversationRecording.Binding.Gone
                    rs.getObject(2) != null -> dk.ternedal.modelrig.desktop.ConversationRecording.Binding.DeletedOnRig
                    rs.getString(1) == null -> dk.ternedal.modelrig.desktop.ConversationRecording.Binding.Unbound
                    else -> dk.ternedal.modelrig.desktop.ConversationRecording.Binding.Bound(rs.getString(1))
                }
            }
        }
    }

    /**
     * Test seam (#2613 P2.1): called inside the open sync transaction after each write, so a
     * test can hold it there and try other operations against the shared connection.
     */
    @Volatile
    internal var syncWriteHook: (() -> Unit)? = null

    private data class SyncRow(
        val id: Long, val clientId: String?, val role: String, val content: String,
        val provisional: Boolean, val media: List<DesktopMediaJobRef>,
    )

    private fun rowsOf(convId: Long): List<SyncRow> = conn.prepareStatement(
        "SELECT id, client_id, role, content, provisional, media_jobs FROM message WHERE conv_id=? ORDER BY id",
    ).use { ps ->
        ps.setLong(1, convId)
        ps.executeQuery().use { rs ->
            buildList {
                while (rs.next()) add(SyncRow(
                    rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4),
                    rs.getInt(5) != 0, DesktopMediaContract.decodeRefs(rs.getString(6)),
                ))
            }
        }
    }

    private data class RefRow(val id: Long, val rigKey: String?, val rigDeleted: Boolean)

    private fun conversationByRef(ref: String): RefRow? =
        conn.prepareStatement("SELECT id, rig_key, rig_deleted_at FROM conversation WHERE ref=?").use { ps ->
            ps.setString(1, ref)
            ps.executeQuery().use { if (it.next()) RefRow(it.getLong(1), it.getString(2), it.getObject(3) != null) else null }
        }

    /** U1-S4: this database as the desktop's side of [dk.ternedal.modelrig.desktop.ConversationSync]. */
    fun syncLocal(): dk.ternedal.modelrig.desktop.ConversationSync.Local = object : dk.ternedal.modelrig.desktop.ConversationSync.Local {
        override fun removedHere(ref: String): Boolean = synchronized(persistLock) { isRemovedHere(ref) }

        override fun rigSeq(ref: String, rigKey: String): Long? {
            return synchronized(persistLock) {
                if (isRemovedHere(ref)) return null
                val (id, key, deleted) = conversationByRef(ref) ?: return 0L
                // U1-S3c-2: one deleted on the rig takes nothing more from it.
                if (deleted || (key != null && key != rigKey)) return null
                return conn.prepareStatement("SELECT rig_seq FROM conversation WHERE id=?").use { ps ->
                    ps.setLong(1, id); ps.executeQuery().use { if (it.next()) it.getLong(1) else 0L }
                }
            }
        }

        override fun boundRefs(rigKey: String): List<String> = synchronized(persistLock) {
            conn.prepareStatement(
                "SELECT ref FROM conversation WHERE rig_key=? AND ref IS NOT NULL AND ref <> '' AND rig_deleted_at IS NULL",
            ).use { ps ->
                ps.setString(1, rigKey)
                ps.executeQuery().use { rs -> buildList { while (rs.next()) add(rs.getString(1)) } }
            }
        }

        override fun markRigDeleted(ref: String, rigKey: String): Boolean = synchronized(persistLock) {
            conn.prepareStatement(
                "UPDATE conversation SET rig_deleted_at=? WHERE ref=? AND rig_key=? AND rig_deleted_at IS NULL",
            ).use { ps ->
                ps.setLong(1, System.currentTimeMillis()); ps.setString(2, ref); ps.setString(3, rigKey)
                ps.executeUpdate() > 0
            }
        }

        override fun applyFromRig(
            conv: dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteConversation,
            rigKey: String,
            messages: List<dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteMessage>,
            lastSeq: Long,
        ): dk.ternedal.modelrig.desktop.ConversationSync.Applied = synchronized(persistLock) {
            require(isConversationRef(conv.id)) { "not a conversation ref" }
            val auto = conn.autoCommit
            conn.autoCommit = false
            try {
                // Re-read inside the transaction: what the desktop saved meanwhile counts, and so does
                // a conversation removed while its page was on the way.
                val existing = conversationByRef(conv.id)
                if (isRemovedHere(conv.id) || existing != null && (existing.rigDeleted || (existing.rigKey != null && existing.rigKey != rigKey))) {
                    conn.rollback()
                    return dk.ternedal.modelrig.desktop.ConversationSync.Applied(false, false, 0, 0)
                }
                var convId = existing?.id
                var created = false
                var added = 0
                var replaced = 0
                val now = System.currentTimeMillis()
                for (m in messages) {
                    // #2475: one media job is shown once per conversation, whichever wrote first.
                    val rows = convId?.let { rowsOf(it) }.orEmpty()
                    val ex = rows.firstOrNull { it.clientId == m.clientMessageId }
                    fun shownElsewhere(except: Long?): Set<String> =
                        rows.filter { it.id != except }.flatMap { r -> r.media.map { it.jobId } }.toSet()
                    if (ex == null) {
                        val incomingIds = m.mediaJobs.map { it.jobId }.toSet()
                        // Only what a restore writes -- an assistant row with no text and no id --
                        // is taken for the rig's message. A row with its own words never is.
                        val adopt = if (incomingIds.isEmpty()) null else rows.firstOrNull { r ->
                            r.clientId.isNullOrEmpty() && r.role == "assistant" && m.role == "assistant" &&
                                r.content.isEmpty() && r.media.any { it.jobId in incomingIds }
                        }
                        if (adopt != null) {
                            val elsewhere = shownElsewhere(adopt.id)
                            val merged = adopt.media + m.mediaJobs.filter { j -> adopt.media.none { it.jobId == j.jobId } && j.jobId !in elsewhere }
                            conn.prepareStatement("UPDATE message SET client_id=?, content=?, media_jobs=?, provisional=0 WHERE id=?").use { ps ->
                                ps.setString(1, m.clientMessageId); ps.setString(2, m.content)
                                ps.setString(3, DesktopMediaContract.encodeRefs(merged)); ps.setLong(4, adopt.id)
                                check(ps.executeUpdate() == 1) { "message adopt failed" }
                            }
                            replaced++
                            syncWriteHook?.invoke()
                            continue
                        }
                        val fresh = m.mediaJobs.filter { it.jobId !in shownElsewhere(null) }
                        if (m.content.isEmpty() && fresh.isEmpty()) continue
                        if (convId == null) {
                            convId = conn.prepareStatement(
                                "INSERT INTO conversation(title, source, model, created_at, updated_at, ref, rig_key) VALUES (?,?,?,?,?,?,?)",
                                java.sql.Statement.RETURN_GENERATED_KEYS,
                            ).use { ps ->
                                ps.setString(1, conv.title.take(48)); ps.setString(2, conv.source); ps.setString(3, conv.model)
                                ps.setLong(4, now); ps.setLong(5, now); ps.setString(6, conv.id); ps.setString(7, rigKey)
                                check(ps.executeUpdate() == 1) { "conversation insert failed" }
                                ps.generatedKeys.use { it.next(); it.getLong(1) }
                            }
                            created = true
                        }
                        conn.prepareStatement("INSERT INTO message(conv_id, role, content, created_at, media_jobs, client_id) VALUES (?,?,?,?,?,?)").use { ps ->
                            ps.setLong(1, convId!!); ps.setString(2, m.role); ps.setString(3, m.content); ps.setLong(4, now)
                            ps.setString(5, DesktopMediaContract.encodeRefs(fresh)); ps.setString(6, m.clientMessageId)
                            check(ps.executeUpdate() == 1) { "message insert failed" }
                        }
                        added++
                        syncWriteHook?.invoke()
                    } else {
                        // The rig is the authority for the text; media is merged, local refs kept.
                        val elsewhere = shownElsewhere(ex.id)
                        val merged = ex.media + m.mediaJobs.filter { j -> ex.media.none { it.jobId == j.jobId } && j.jobId !in elsewhere }
                        if (ex.provisional || ex.content != m.content || merged != ex.media) {
                            conn.prepareStatement("UPDATE message SET content=?, media_jobs=?, provisional=0 WHERE id=?").use { ps ->
                                ps.setString(1, m.content); ps.setString(2, DesktopMediaContract.encodeRefs(merged)); ps.setLong(3, ex.id)
                                check(ps.executeUpdate() == 1) { "message update failed" }
                            }
                            replaced++
                            syncWriteHook?.invoke()
                        }
                    }
                }
                convId?.let { id ->
                    // Never backwards: an older page applied late does not undo a newer one.
                    conn.prepareStatement(
                        "UPDATE conversation SET rig_key=COALESCE(rig_key, ?), rig_seq=MAX(rig_seq, ?)" +
                            (if (added + replaced > 0) ", updated_at=?" else "") + " WHERE id=?",
                    ).use { ps ->
                        ps.setString(1, rigKey); ps.setLong(2, lastSeq)
                        if (added + replaced > 0) { ps.setLong(3, now); ps.setLong(4, id) } else ps.setLong(3, id)
                        check(ps.executeUpdate() == 1) { "conversation cursor update failed" }
                    }
                }
                conn.commit()
                dk.ternedal.modelrig.desktop.ConversationSync.Applied(true, created, added, replaced)
            } catch (e: Exception) {
                conn.rollback()
                throw e
            } finally {
                conn.autoCommit = auto
            }
        }
    }

    fun loadMessages(convId: Long): List<MsgRow> {
        return synchronized(persistLock) {
            val out = mutableListOf<MsgRow>()
            // U1-S3c-4: the saved client id comes back, so a retry names the same message.
            conn.prepareStatement("SELECT role, content, created_at, media_jobs, client_id, provisional, repeatable FROM message WHERE conv_id=? ORDER BY id ASC").use { ps ->
                ps.setLong(1, convId)
                ps.executeQuery().use { rs ->
                    while (rs.next()) out.add(MsgRow(rs.getString(1), rs.getString(2), rs.getLong(3), rs.getString(4).orEmpty(), rs.getString(5), rs.getInt(6), rs.getInt(7) != 0))
                }
            }
            return out
        }
    }

    fun listConversations(): List<ConvMeta> {
        return synchronized(persistLock) {
            val out = mutableListOf<ConvMeta>()
            conn.createStatement().use { st ->
                st.executeQuery(
                    "SELECT id, title, source, model, updated_at, rig_deleted_at FROM conversation ORDER BY updated_at DESC",
                ).use { rs ->
                    while (rs.next()) {
                        out.add(ConvMeta(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getLong(5),
                            rs.getObject(6)?.let { rs.getLong(6) }))
                    }
                }
            }
            return out
        }
    }

    fun latestConversationId(): Long? {
        return synchronized(persistLock) {
            conn.createStatement().use { st ->
                st.executeQuery("SELECT id FROM conversation ORDER BY updated_at DESC LIMIT 1").use { rs ->
                    return if (rs.next()) rs.getLong(1) else null
                }
            }
        }
    }

    fun conversationMeta(convId: Long): ConvMeta? {
        return synchronized(persistLock) {
            conn.prepareStatement(
                "SELECT id, title, source, model, updated_at, rig_deleted_at FROM conversation WHERE id=?",
            ).use { ps ->
                ps.setLong(1, convId)
                ps.executeQuery().use { rs ->
                    return if (rs.next()) {
                        ConvMeta(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getLong(5),
                            rs.getObject(6)?.let { rs.getLong(6) })
                    } else null
                }
            }
        }
    }

    /**
     * Removes the conversation here and, in the same transaction, remembers it as removed, so no
     * sync brings it back and the next one deletes it on the rig (the same rule as Android).
     * Returns it with its rig when one is known to have it, for an attempt at once.
     */
    fun deleteConversation(convId: Long): dk.ternedal.modelrig.desktop.ConversationSync.Removed? = synchronized(persistLock) {
        val auto = conn.autoCommit
        conn.autoCommit = false
        try {
            val (ref, onRig) = conn.prepareStatement("SELECT ref, rig_key, rig_deleted_at FROM conversation WHERE id=?").use { ps ->
                ps.setLong(1, convId)
                ps.executeQuery().use { rs ->
                    if (!rs.next()) null to null
                    else rs.getString(1)?.ifEmpty { null } to rs.getString(2).takeIf { rs.getObject(3) == null }
                }
            }
            // Removed first: should even the rollback fail, what is left may be a conversation that comes
            // back, but never one that is still here and gets deleted on the rig.
            conn.prepareStatement("DELETE FROM conversation WHERE id=?").use { ps ->
                ps.setLong(1, convId); ps.executeUpdate()
            }
            if (ref != null) conn.prepareStatement("INSERT OR IGNORE INTO removed_conversation(ref) VALUES(?)").use { ps ->
                ps.setString(1, ref); ps.executeUpdate()
            }
            conn.commit()
            if (ref != null && onRig != null) dk.ternedal.modelrig.desktop.ConversationSync.Removed(ref, onRig) else null
        } catch (e: Exception) {
            conn.rollback()
            throw e
        } finally {
            conn.autoCommit = auto
        }
    }

    /**
     * Removes every conversation the rig has said is deleted (Anders 24/12: "Slet" also removes the
     * copy on the other devices), and remembers them like the user's own deletes. Only the rig's
     * own word made the mark, so nothing is asked again. Returns their ids here.
     */
    fun removeDeletedOnRig(): List<Long> = synchronized(persistLock) {
        val auto = conn.autoCommit
        conn.autoCommit = false
        try {
            val marked = conn.createStatement().use { st ->
                st.executeQuery("SELECT id, ref FROM conversation WHERE rig_deleted_at IS NOT NULL").use { rs ->
                    buildList { while (rs.next()) add(rs.getLong(1) to rs.getString(2)) }
                }
            }
            if (marked.isNotEmpty()) {
                conn.createStatement().use { it.executeUpdate("DELETE FROM conversation WHERE rig_deleted_at IS NOT NULL") }
                conn.prepareStatement("INSERT OR IGNORE INTO removed_conversation(ref) VALUES(?)").use { ps ->
                    for ((_, ref) in marked) if (!ref.isNullOrEmpty()) { ps.setString(1, ref); ps.executeUpdate() }
                }
            }
            conn.commit()
            marked.map { it.first }
        } catch (e: Exception) {
            conn.rollback()
            throw e
        } finally {
            conn.autoCommit = auto
        }
    }

    private fun isRemovedHere(ref: String): Boolean =
        conn.prepareStatement("SELECT 1 FROM removed_conversation WHERE ref=?").use { ps ->
            ps.setString(1, ref); ps.executeQuery().use { it.next() }
        }

    // Rename a conversation's title. Mirrors Android's ChatDb.renameConversation
    // (UPDATE conversation SET title=? WHERE id=?). Title is trimmed by the
    // caller; an empty title is allowed (the list falls back to "(uden titel)").
    fun renameConversation(convId: Long, newTitle: String) {
        return synchronized(persistLock) {
            conn.prepareStatement("UPDATE conversation SET title=? WHERE id=?").use { ps ->
                ps.setString(1, newTitle); ps.setLong(2, convId); ps.executeUpdate()
            }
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
        loadMessages(convId).forEach { row ->
            val who = if (row.role == "user") "**Du:**" else "**Model:**"
            val (text, note) = dk.ternedal.modelrig.desktop.InterruptedReply.split(row)
            sb.append(who).append('\n').append(text)
            note?.let { sb.append('\n').append(it) }
            sb.append("\n\n")
        }
        return sb.toString().trimEnd() + "\n"
    }

    // ---- presets (saved system instructions per source, for quick-switch) ----

    fun savePreset(source: String, name: String, prompt: String): Long {
        return synchronized(persistLock) {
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
    }

    fun listPresets(source: String): List<PresetMeta> {
        return synchronized(persistLock) {
            val out = mutableListOf<PresetMeta>()
            conn.prepareStatement("SELECT id, source, name, prompt FROM preset WHERE source=? ORDER BY created_at DESC").use { ps ->
                ps.setString(1, source)
                ps.executeQuery().use { rs ->
                    while (rs.next()) out.add(PresetMeta(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4)))
                }
            }
            return out
        }
    }

    fun deletePreset(id: Long) {
        return synchronized(persistLock) {
            conn.prepareStatement("DELETE FROM preset WHERE id=?").use { ps ->
                ps.setLong(1, id); ps.executeUpdate()
            }
        }
    }

    companion object {
        /** An interrupted reply saved before U1-S3c-4: this pc's line "[afbrudt: ...]" is the last line of the text. */
        const val PROVISIONAL_WITH_LINE = 1
        /** An interrupted reply whose text is only what arrived. */
        const val PROVISIONAL_TEXT_ONLY = 2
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

    private fun getRawSetting(key: String): String? = synchronized(persistLock) { conn.prepareStatement(
        "SELECT value FROM setting WHERE key = ?",
    ).use { st ->
        st.setString(1, key)
        st.executeQuery().use { rs -> if (rs.next()) rs.getString(1) else null }
    } }

    private fun putRawSetting(key: String, value: String) {
        return synchronized(persistLock) {
            conn.prepareStatement(
                "INSERT INTO setting(key, value) VALUES(?, ?) " +
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ).use { st ->
                st.setString(1, key); st.setString(2, value); st.executeUpdate()
            }
        }
    }

    override fun close() {
        return synchronized(persistLock) {
            conn.close()
        }
    }
}
