package dk.ternedal.modelrig.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import dk.ternedal.modelrig.logic.RigProfileTokenResolution
import dk.ternedal.modelrig.logic.RigProfileTokenResolver
import dk.ternedal.modelrig.net.MediaJobRef
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/**
 * Conversation persistence. Uses Android's built-in SQLite (no new dependency),
 * schema versioned via SQLiteOpenHelper. Messages are written once when complete
 * (streaming deltas are not persisted per-token — an in-flight reply is lost on a
 * crash; accepted V1 tradeoff).
 */
class ChatDb(context: Context) : SQLiteOpenHelper(context, "modelrig.db", null, SCHEMA_VERSION) {

    data class ConvMeta(
        val id: Long,
        val title: String,
        val source: String,
        val model: String,
        val updatedAt: Long,
        // U1-S3c: when the rig reported this conversation deleted (epoch ms), else null.
        // Kept locally and read-only until the user deletes it here (#2541, 17/12).
        val rigDeletedAt: Long? = null,
        /** U5-V6a: the cloud wrote at least one of the saved answers, whatever [source] it began with. */
        val cloudAnswered: Boolean = false,
    )

    data class PresetMeta(
        val id: Long,
        val source: String,
        val name: String,
        val prompt: String,
    )

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE conversation(
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 title TEXT NOT NULL DEFAULT '',
                 source TEXT NOT NULL,
                 model TEXT NOT NULL DEFAULT '',
                 created_at INTEGER NOT NULL,
                 updated_at INTEGER NOT NULL)""",
        )
        db.execSQL(
            """CREATE TABLE message(
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 conv_id INTEGER NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
                 role TEXT NOT NULL,
                 content TEXT NOT NULL,
                 created_at INTEGER NOT NULL,
                 media_jobs TEXT NOT NULL DEFAULT '')""",
        )
        db.execSQL("CREATE INDEX idx_message_conv ON message(conv_id)")
        db.execSQL(PRESET_TABLE_SQL)
        db.execSQL(RIG_PROFILE_TABLE_SQL)
    }

    override fun onUpgrade(db: SQLiteDatabase, oldV: Int, newV: Int) {
        // v1 -> v2: added the preset table. v2 -> v3: added rig_profile.
        // message.media_jobs (#2419) is NOT a version step: see ensureMediaJobsColumn.
        if (oldV < 2) db.execSQL(PRESET_TABLE_SQL)
        if (oldV < 3) db.execSQL(RIG_PROFILE_TABLE_SQL)
    }

    override fun onOpen(db: SQLiteDatabase) {
        super.onOpen(db)
        db.execSQL("PRAGMA foreign_keys=ON")
        ensureMediaJobsColumn(db)
        ensureConversationRefColumn(db)
        ensureRigSeqColumn(db)
        ensureClientIdColumn(db)
        ensureU1Columns(db)
    }

    /**
     * U1-S3: `message.provisional` (1 = a reply the phone saved incomplete, e.g. stopped;
     * the rig's complete reply under the same id replaces it), `conversation.rig_key` (the
     * rig a conversation's authority lives on), and unique indexes so one client id is one
     * row per conversation and one rig id one conversation. Added in place, no version bump.
     */
    private fun ensureU1Columns(db: SQLiteDatabase) {
        if (db.isReadOnly) return
        fun has(table: String, col: String) = db.rawQuery("PRAGMA table_info($table)", null).use { c ->
            val name = c.getColumnIndex("name")
            var found = false
            while (name >= 0 && c.moveToNext()) if (c.getString(name) == col) found = true
            found
        }
        if (!has("message", "provisional")) db.execSQL("ALTER TABLE message ADD COLUMN provisional INTEGER NOT NULL DEFAULT 0")
        // P2.1a on #2668: whether a user message may be sent again. Set on messages stored from here
        // on, taken away before an unrecorded tool turn is sent. Messages from before the column
        // stay 0: how they were sent is not known, so they are never retried after a reopen.
        if (!has("message", "repeatable")) db.execSQL("ALTER TABLE message ADD COLUMN repeatable INTEGER NOT NULL DEFAULT 0")
        if (!has("conversation", "rig_key")) db.execSQL("ALTER TABLE conversation ADD COLUMN rig_key TEXT")
        // U5-V5c: the cloud model that wrote a reply (CloudAnswer.stored), null when none is known
        // to have: the rig's replies, and every reply from before the column.
        if (!has("message", "cloud")) db.execSQL("ALTER TABLE message ADD COLUMN cloud TEXT")
        // U1-S3c: set once the rig answers 410 for this conversation; never cleared.
        if (!has("conversation", "rig_deleted_at")) db.execSQL("ALTER TABLE conversation ADD COLUMN rig_deleted_at INTEGER")
        // What the user removed here (Anders 24/12: "slet" also means on the rig). Only the rig's
        // id, kept for good: a sync that meets it on a rig deletes it there instead of taking it.
        db.execSQL("CREATE TABLE IF NOT EXISTS removed_conversation(ref TEXT PRIMARY KEY)")
        // Best effort on an existing file: if it already holds duplicates the index is not
        // made, and the transactional re-check in applyFromRig still holds.
        runCatching {
            db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS message_conv_client ON message(conv_id, client_id) WHERE client_id IS NOT NULL AND client_id <> ''")
        }
        runCatching {
            db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS conversation_ref_unique ON conversation(ref) WHERE ref IS NOT NULL AND ref <> ''")
        }
    }

    private data class SyncRow(
        val id: Long, val clientId: String?, val role: String, val content: String,
        val provisional: Boolean, val media: List<MediaJobRef>,
    )

    private fun rowsOf(db: SQLiteDatabase, convId: Long): List<SyncRow> = db.rawQuery(
        "SELECT id, client_id, role, content, provisional, media_jobs FROM message WHERE conv_id=? ORDER BY id",
        arrayOf(convId.toString()),
    ).use { c ->
        buildList {
            while (c.moveToNext()) add(SyncRow(
                c.getLong(0), if (c.isNull(1)) null else c.getString(1), c.getString(2), c.getString(3),
                c.getInt(4) != 0, decodeMediaJobs(c.getString(5)),
            ))
        }
    }

    /** U1-S3 (P2.5a): this conversation's binding to a rig. */
    fun bindingOf(convId: Long?): dk.ternedal.modelrig.logic.RecordedRigTurn.Binding {
        if (convId == null) return dk.ternedal.modelrig.logic.RecordedRigTurn.Binding.Unbound
        return readableDatabase.rawQuery("SELECT rig_key, rig_deleted_at FROM conversation WHERE id=?", arrayOf(convId.toString())).use { c ->
            when {
                !c.moveToFirst() -> dk.ternedal.modelrig.logic.RecordedRigTurn.Binding.Gone
                !c.isNull(1) -> dk.ternedal.modelrig.logic.RecordedRigTurn.Binding.DeletedOnRig
                c.isNull(0) -> dk.ternedal.modelrig.logic.RecordedRigTurn.Binding.Unbound
                else -> dk.ternedal.modelrig.logic.RecordedRigTurn.Binding.Bound(c.getString(0))
            }
        }
    }

    /**
     * U1-S3 (P2.5): the rig a conversation's authority lives on. Unbound: bind it to [rigKey].
     * Returns whether the conversation belongs to [rigKey], so one rig's conversation is never
     * recorded on, or merged from, another.
     */
    fun bindRig(convId: Long, rigKey: String): Boolean = synchronized(persistLock) {
        val db = writableDatabase
        db.execSQL("UPDATE conversation SET rig_key=? WHERE id=? AND rig_key IS NULL", arrayOf<Any>(rigKey, convId))
        // U1-S3c (P2.3 on #2629, rev. 2): a conversation deleted on the rig is bound to nothing
        // more: no turn or writeback for it may pass as "bound to this rig".
        db.rawQuery("SELECT rig_key, rig_deleted_at FROM conversation WHERE id=?", arrayOf(convId.toString())).use { c ->
            c.moveToFirst() && c.getString(0) == rigKey && c.isNull(1)
        }
    }

    /**
     * U1-S3b: `message.client_id` -- the message's client id in the rig's conversation
     * authority (the user message's own, or the reply's derived one). A sync adds only the
     * rig's messages whose id this conversation does not hold, so nothing comes twice and a
     * reply the rig recorded but the phone never received still arrives. No version bump.
     */
    private fun ensureClientIdColumn(db: SQLiteDatabase) {
        if (db.isReadOnly) return
        val present = db.rawQuery("PRAGMA table_info(message)", null).use { c ->
            val name = c.getColumnIndex("name")
            var found = false
            while (name >= 0 && c.moveToNext()) if (c.getString(name) == "client_id") found = true
            found
        }
        if (!present) db.execSQL(CLIENT_ID_COLUMN_SQL)
    }

    /**
     * U1-S3b: `conversation.rig_seq` -- the last message seq this phone has taken from the
     * rig's conversation authority. Added like `ref` and `media_jobs`: no version bump.
     */
    private fun ensureRigSeqColumn(db: SQLiteDatabase) {
        if (db.isReadOnly) return
        val present = db.rawQuery("PRAGMA table_info(conversation)", null).use { c ->
            val name = c.getColumnIndex("name")
            var found = false
            while (name >= 0 && c.moveToNext()) if (c.getString(name) == "rig_seq") found = true
            found
        }
        if (!present) db.execSQL(RIG_SEQ_COLUMN_SQL)
    }

    /** U1-S3b: this database as the phone's side of [dk.ternedal.modelrig.logic.ConversationSync]. */
    fun syncLocal(): dk.ternedal.modelrig.logic.ConversationSync.Local = object : dk.ternedal.modelrig.logic.ConversationSync.Local {
        override fun removedHere(ref: String): Boolean = isRemovedHere(readableDatabase, ref)

        override fun rigSeq(ref: String, rigKey: String): Long? =
            if (removedHere(ref)) null else readableDatabase.rawQuery("SELECT rig_seq, rig_key, rig_deleted_at FROM conversation WHERE ref=?", arrayOf(ref)).use { c ->
                when {
                    !c.moveToFirst() -> 0L
                    !c.isNull(1) && c.getString(1) != rigKey -> null // another rig's conversation
                    !c.isNull(2) -> null // deleted on the rig (S3c): nothing more is taken
                    else -> c.getLong(0)
                }
            }

        override fun boundRefs(rigKey: String): List<String> =
            readableDatabase.rawQuery(
                "SELECT ref FROM conversation WHERE rig_key=? AND ref IS NOT NULL AND ref <> '' AND rig_deleted_at IS NULL",
                arrayOf(rigKey),
            ).use { c -> buildList { while (c.moveToNext()) add(c.getString(0)) } }

        override fun markRigDeleted(ref: String, rigKey: String): Boolean = storing {
            writableDatabase.compileStatement(
                "UPDATE conversation SET rig_deleted_at=? WHERE ref=? AND rig_key=? AND rig_deleted_at IS NULL",
            ).use { st ->
                st.bindLong(1, System.currentTimeMillis()); st.bindString(2, ref); st.bindString(3, rigKey)
                st.executeUpdateDelete() > 0
            }
        }

        override fun applyFromRig(
            conv: dk.ternedal.modelrig.net.ConversationClient.RemoteConversation,
            rigKey: String,
            messages: List<dk.ternedal.modelrig.net.ConversationClient.RemoteMessage>,
            lastSeq: Long,
        ): dk.ternedal.modelrig.logic.ConversationSync.Applied = storing {
            val db = writableDatabase
            db.beginTransaction()
            try {
                val now = System.currentTimeMillis()
                // Re-read inside the transaction: a local save or another pull may have run, or the
                // user may have removed the conversation while its page was on the way.
                if (isRemovedHere(db, conv.id)) {
                    return@storing dk.ternedal.modelrig.logic.ConversationSync.Applied(false, false, 0, 0)
                }
                var convId: Long? = null
                db.rawQuery("SELECT id, rig_key, rig_deleted_at FROM conversation WHERE ref=?", arrayOf(conv.id)).use { c ->
                    if (c.moveToFirst()) {
                        if ((!c.isNull(1) && c.getString(1) != rigKey) || !c.isNull(2)) {
                            return@storing dk.ternedal.modelrig.logic.ConversationSync.Applied(false, false, 0, 0)
                        }
                        convId = c.getLong(0)
                    }
                }
                var created = false
                var added = 0
                var replaced = 0
                for (m in messages) {
                    // P2.2b (#2475): one media job is shown once per conversation, whichever of a
                    // restore and a pull wrote first. Every row of the conversation, read inside
                    // this transaction: (row id, client id, role, content, provisional, jobs).
                    val rows = convId?.let { id -> rowsOf(db, id) }.orEmpty()
                    val ex = rows.firstOrNull { it.clientId == m.clientMessageId }
                    fun shownElsewhere(except: Long?): Set<String> =
                        rows.filter { it.id != except }.flatMap { r -> r.media.map { it.jobId } }.toSet()
                    when {
                        ex == null -> {
                            val incomingIds = m.mediaJobs.map { it.jobId }.toSet()
                            // A restore saved this message's jobs without an id (the app died before
                            // its own save): that row becomes this message, under the rig's id.
                            val adopt = if (incomingIds.isEmpty()) null else rows.firstOrNull { r ->
                                // Only what a restore writes: an assistant row with no text and no
                                // id. A row with its own words is never taken for another message.
                                r.clientId.isNullOrEmpty() && r.role == "assistant" && m.role == "assistant" &&
                                    r.content.isEmpty() && r.media.any { it.jobId in incomingIds }
                            }
                            if (adopt != null) {
                                val elsewhere = shownElsewhere(adopt.id)
                                val merged = adopt.media + m.mediaJobs.filter { j ->
                                    adopt.media.none { it.jobId == j.jobId } && j.jobId !in elsewhere
                                }
                                db.execSQL(
                                    "UPDATE message SET client_id=?, content=?, media_jobs=?, provisional=0 WHERE id=?",
                                    arrayOf<Any>(m.clientMessageId, m.content, encodeMediaJobs(merged), adopt.id),
                                )
                                replaced++
                                continue
                            }
                            val elsewhere = shownElsewhere(null)
                            val fresh = m.mediaJobs.filter { it.jobId !in elsewhere }
                            // Nothing left to show: not written (the #2475 rule for every save).
                            if (m.content.isEmpty() && fresh.isEmpty()) continue
                            if (convId == null) {
                                val id = db.insert("conversation", null, ContentValues().apply {
                                    put("title", conv.title.take(48)); put("source", conv.source); put("model", conv.model)
                                    put("created_at", now); put("updated_at", now); put("ref", conv.id); put("rig_key", rigKey)
                                })
                                check(id != -1L) { "conversation insert failed" }
                                convId = id
                                created = true
                            }
                            val row = db.insert("message", null, ContentValues().apply {
                                put("conv_id", convId); put("role", m.role); put("content", m.content)
                                put("created_at", now); put("media_jobs", encodeMediaJobs(fresh)); put("client_id", m.clientMessageId)
                            })
                            check(row != -1L) { "message insert failed" }
                            added++
                        }
                        else -> {
                            // The rig is the authority for the text: a provisional (incomplete) local
                            // reply, or one whose text differs, takes the rig's. Media is merged: the
                            // rig's jobs are added unless another row shows them; local ones stay.
                            val elsewhere = shownElsewhere(ex.id)
                            val merged = ex.media + m.mediaJobs.filter { j ->
                                ex.media.none { it.jobId == j.jobId } && j.jobId !in elsewhere
                            }
                            // U5-V5c: from here on this is the rig's copy. Equal words are no proof that
                            // the cloud wrote it (the rig may have answered the turn itself), so only a
                            // mark known to fit the rig's copy stays, and only with its words.
                            db.execSQL(
                                "UPDATE message SET cloud=NULL WHERE id=? AND cloud IS NOT NULL AND (content<>? OR substr(cloud,1,2) NOT IN ('C:','F:'))",
                                arrayOf<Any>(ex.id, m.content),
                            )
                            if (ex.provisional || ex.content != m.content || merged != ex.media) {
                                db.execSQL(
                                    "UPDATE message SET content=?, media_jobs=?, provisional=0 WHERE id=?",
                                    arrayOf<Any>(m.content, encodeMediaJobs(merged), ex.id),
                                )
                                replaced++
                            }
                        }
                    }
                }
                convId?.let { id ->
                    db.execSQL("UPDATE conversation SET rig_key=COALESCE(rig_key, ?) WHERE id=?", arrayOf<Any>(rigKey, id))
                    // Never backwards; moved only with the messages it covers, in this transaction.
                    db.execSQL(
                        "UPDATE conversation SET rig_seq=MAX(rig_seq, ?)" + (if (added + replaced == 0) "" else ", updated_at=?") + " WHERE id=?",
                        if (added + replaced == 0) arrayOf<Any>(lastSeq, id) else arrayOf<Any>(lastSeq, now, id),
                    )
                }
                syncWriteHook?.invoke() // tests: a sync holding its transaction (and the lock)
                db.setTransactionSuccessful()
                dk.ternedal.modelrig.logic.ConversationSync.Applied(true, created, added, replaced)
            } finally {
                db.endTransaction()
            }
        }
    }

    /**
     * #2475: `conversation.ref` -- a random UUID per conversation, sent to the rig as the
     * turn's `conversation_id` so a media job it queues records which conversation asked
     * for it. Added like `media_jobs`: no version bump, so the previous app version still
     * opens the file. Rows from before get theirs lazily in [conversationRef].
     */
    private fun ensureConversationRefColumn(db: SQLiteDatabase) {
        if (db.isReadOnly) return
        val present = db.rawQuery("PRAGMA table_info(conversation)", null).use { c ->
            val name = c.getColumnIndex("name")
            var found = false
            while (name >= 0 && c.moveToNext()) if (c.getString(name) == "ref") found = true
            found
        }
        if (!present) db.execSQL(CONVERSATION_REF_COLUMN_SQL)
    }

    /**
     * The conversation's rig-facing id (#2475): a canonical lowercase UUID, minted once and
     * kept. Never the local row number -- every device has a conversation 5. Null only when
     * the conversation is gone.
     */
    fun conversationRef(convId: Long): String? {
        val db = writableDatabase
        fun read(): String? = db.rawQuery("SELECT ref FROM conversation WHERE id=?", arrayOf(convId.toString())).use {
            if (it.moveToFirst()) (if (it.isNull(0)) "" else it.getString(0)) else null
        }
        val current = read() ?: return null
        if (isConversationRef(current)) return current
        // Only fills an empty ref: a concurrent caller that won keeps its value.
        db.execSQL("UPDATE conversation SET ref=? WHERE id=? AND (ref IS NULL OR ref='')",
            arrayOf<Any>(newConversationRef(), convId))
        return read()?.takeIf { isConversationRef(it) }
    }

    private val persistLock = Any()

    /** Tests only: runs inside a sync page's open transaction, under the lock. */
    @androidx.annotation.VisibleForTesting
    internal var syncWriteHook: (() -> Unit)? = null

    /**
     * #2475: decide what [recent] adds to this conversation and save it, in one serialized
     * step -- overlapping restores (a reopened conversation while the previous restore is
     * still writing) can never save the same job twice. Returns what was saved.
     */
    fun addMissingMediaJobs(convId: Long, recent: List<dk.ternedal.modelrig.net.RecentMediaJob>): List<MediaJobRef> =
        storing {
            if (isRigDeleted(convId)) return emptyList() // U1-S3c: read-only
            val ref = conversationRef(convId) ?: return emptyList()
            val missing = dk.ternedal.modelrig.logic.MediaJobReconcile.missing(recent, ref, mediaJobIds(convId))
            if (missing.isNotEmpty()) addMessageLocked(convId, "assistant", "", missing)
            missing
        }

    /** Every media job id this conversation already shows (any message). */
    fun mediaJobIds(convId: Long): Set<String> =
        loadMessagesWithMedia(convId).flatMap { m -> m.mediaJobs.map { it.jobId } }.toSet()

    /**
     * #2419: `message.media_jobs` -- the image jobs an assistant turn queued, so the
     * bubble survives an app restart -- is added here, when it is missing, and **not**
     * through a schema version bump.
     *
     * A bump would make the database unreadable to the app version before it:
     * SQLiteOpenHelper refuses to open a newer database ("Can't downgrade database
     * from version 4 to 3"), and that app has no onDowngrade. So trying a build with
     * media bubbles and going back to the released app -- or an updater rollback to
     * it -- would crash on every start until the app's data, every stored
     * conversation, was cleared. Without the bump the older app opens the same file
     * and never notices the extra column: its INSERT gets the default, its SELECT
     * names its own columns.
     */
    private fun ensureMediaJobsColumn(db: SQLiteDatabase) {
        if (db.isReadOnly) return
        val present = db.rawQuery("PRAGMA table_info(message)", null).use { c ->
            val name = c.getColumnIndex("name")
            var found = false
            while (name >= 0 && c.moveToNext()) if (c.getString(name) == "media_jobs") found = true
            found
        }
        if (!present) db.execSQL(MEDIA_JOBS_COLUMN_SQL)
    }

    fun newConversation(source: String, model: String, title: String): Long {
        val now = System.currentTimeMillis()
        return writableDatabase.insert("conversation", null, ContentValues().apply {
            put("title", title.take(48))
            put("source", source)
            put("model", model)
            put("created_at", now)
            put("updated_at", now)
            put("ref", newConversationRef())
        }).also { historyStored() }
    }

    /**
     * #2419: [mediaJobs] are the 32-hex ids of image jobs the turn queued; stored
     * comma-separated, only well-formed ids, so a restart redraws the bubbles.
     */
    /**
     * #2475 invariant: a media job appears at most once per conversation. Every write that
     * carries media -- an ordinary turn, a card, a restore -- goes through [persistLock] and
     * drops the jobs the conversation already shows, so a turn and a restore that overlap
     * can never save the same job twice, whichever writes first. A message that would then
     * carry neither text nor media is not written.
     */
    /** Whether the message is in the conversation now (false: gone, or deleted on the rig). */
    fun addMessage(
        convId: Long,
        role: String,
        content: String,
        mediaJobs: List<MediaJobRef> = emptyList(),
        clientId: String? = null,
        provisional: Boolean = false,
    ): Boolean = storing { addMessageLocked(convId, role, content, mediaJobs, clientId, provisional) }

    /** An assistant line, with what the write itself found (P2.1 on #2689). */
    fun saveLine(convId: Long, text: String, mediaJobs: List<MediaJobRef>, clientId: String? = null): dk.ternedal.modelrig.logic.LocalSave.Outcome =
        storing { storeLocked(convId, "assistant", text, mediaJobs, clientId, false) }

    /**
     * U1-S3f rev. 2 (P2.2a on #2649): a finished tool turn's reply row ([replyText] null: none)
     * and this device's [note] under it, in one transaction: both are kept or neither, so the
     * note cannot be lost between two writes. Unless stored, nothing is written, and the
     * answer is why: the conversation is gone or read-only, or the write failed.
     */
    fun addReplyAndNote(
        convId: Long,
        replyText: String?,
        mediaJobs: List<MediaJobRef>,
        clientId: String?,
        provisional: Boolean,
        note: String?,
        cloud: dk.ternedal.modelrig.logic.CloudAnswer? = null,
    ): dk.ternedal.modelrig.logic.LocalSave.Outcome = storing {
        val stored = dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED
        val db = writableDatabase
        db.beginTransaction()
        try {
            var result = if (replyText == null) stored else storeLocked(convId, "assistant", replyText, mediaJobs, clientId, provisional, cloud)
            if (result == stored && note != null) result = storeLocked(convId, "assistant", note, emptyList(), null, false)
            if (result == stored) db.setTransactionSuccessful()
            result
        } finally {
            db.endTransaction()
        }
    }

    /**
     * U5-V5c: the rig stored this phone's writeback of [words] as a new message, so its copy under
     * [clientId] is the cloud's. Also after a sync that already took the unproven mark away.
     */
    fun cloudReplyIsOnRig(convId: Long, clientId: String, words: String, by: dk.ternedal.modelrig.logic.CloudAnswer) = storing {
        writableDatabase.execSQL(
            "UPDATE message SET cloud=? WHERE conv_id=? AND client_id=? AND role='assistant' AND content=?",
            arrayOf<Any>(by.copy(onRig = true).storedFor(words), convId, clientId, words),
        )
    }

    private fun addMessageLocked(
        convId: Long, role: String, content: String, mediaJobs: List<MediaJobRef>, clientId: String? = null, provisional: Boolean = false,
    ): Boolean = storeLocked(convId, role, content, mediaJobs, clientId, provisional) == dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED

    private fun storeLocked(
        convId: Long,
        role: String,
        content: String,
        mediaJobs: List<MediaJobRef>,
        clientId: String? = null,
        provisional: Boolean = false,
        cloud: dk.ternedal.modelrig.logic.CloudAnswer? = null,
    ): dk.ternedal.modelrig.logic.LocalSave.Outcome {
        val media = if (mediaJobs.isEmpty()) emptyList() else {
            val known = mediaJobIds(convId)
            val fresh = mediaJobs.filter { it.jobId !in known }
            if (fresh.isEmpty() && content.isEmpty()) return dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED // nothing new: already there
            fresh
        }
        val now = System.currentTimeMillis()
        val db = writableDatabase
        // If the conversation was deleted mid-send, skip rather than insert an
        // orphan / touch a gone row. (SQLiteDatabase.insert wouldn't throw here,
        // but the desktop path with JDBC does -- keep both consistent.)
        // U1-S3c (P2.2 on #2629): a conversation deleted on the rig is read-only: nothing is
        // written to it, also by a turn already under way when it was marked. The mark and
        // this check both run under persistLock, so neither can slip between the other.
        db.rawQuery("SELECT 1 FROM conversation WHERE id=? AND rig_deleted_at IS NULL", arrayOf(convId.toString())).use {
            if (!it.moveToFirst()) return dk.ternedal.modelrig.logic.LocalSave.Outcome.READ_ONLY // gone, or deleted on the rig (read-only)
        }
        val id = clientId?.takeIf { isConversationRef(it) }
        // U1-S3 (P2.2): one client id is one row. If a sync already brought this message
        // from the rig, the phone's own save does not add a second copy; the rig's text
        // stays (it is the authority), a provisional save never overwrites a complete one.
        if (id != null) {
            val present = db.rawQuery(
                "SELECT id, media_jobs FROM message WHERE conv_id=? AND client_id=?", arrayOf(convId.toString(), id),
            ).use { if (it.moveToFirst()) it.getLong(0) to decodeMediaJobs(it.getString(1)) else null }
            if (present != null) {
                // P2.2b.2: the text and provisional state stay the rig's; media refs this save
                // holds that the conversation does not yet show are added to the same row.
                if (media.isNotEmpty()) {
                    db.execSQL(
                        "UPDATE message SET media_jobs=? WHERE id=?",
                        arrayOf<Any>(encodeMediaJobs(present.second + media), present.first),
                    )
                }
                // The row may be the rig's copy: marked only if that copy is known to be this answer.
                if (cloud != null && cloud.onRig) db.execSQL("UPDATE message SET cloud=? WHERE id=? AND content=?", arrayOf<Any>(cloud.storedFor(content), present.first, content))
                return dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED // already there
            }
        }
        val rowId = db.insert("message", null, ContentValues().apply {
            put("conv_id", convId)
            put("role", role)
            put("content", content)
            put("created_at", now)
            put("media_jobs", encodeMediaJobs(media))
            if (id != null) put("client_id", id)
            put("provisional", if (provisional) dk.ternedal.modelrig.logic.InterruptedReply.TEXT_ONLY else 0)
            put("repeatable", if (role == "user" && id != null) 1 else 0)
            if (cloud != null) put("cloud", cloud.storedFor(content))
        })
        // U1-S3c (P1.1 on #2629, rev. 4): insert() reports a failure as -1, not an exception;
        // only a stored row counts as the message being in the conversation.
        if (rowId == -1L) return dk.ternedal.modelrig.logic.LocalSave.Outcome.FAILED
        // The row is stored: the message is in the conversation. Moving the conversation up the
        // list is secondary; if that fails the message is still taken (P1.1 on #2629, rev. 5).
        try {
            db.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf(now, convId))
        } catch (_: android.database.SQLException) {
        }
        return dk.ternedal.modelrig.logic.LocalSave.Outcome.STORED
    }

    /** One stored message with what the bubble needs; [loadMessages] is the text-only view of the same rows. */
    // U1-S3c-3: [clientId] is the message's id in the rig's conversation authority, if it has
    // one; a retry after a reopen sends the message under it again.
    data class StoredMessage(val role: String, val content: String, val mediaJobs: List<MediaJobRef>, val clientId: String? = null, val repeatable: Boolean = false,
        // How an interrupted reply was saved (logic.InterruptedReply; 0: not interrupted).
        val provisional: Int = 0,
        val cloud: dk.ternedal.modelrig.logic.CloudAnswer? = null)

    fun loadMessagesWithMedia(convId: Long): List<StoredMessage> {
        val out = mutableListOf<StoredMessage>()
        readableDatabase.rawQuery(
            "SELECT role, content, media_jobs, client_id, repeatable, provisional, cloud FROM message WHERE conv_id=? ORDER BY id ASC",
            arrayOf(convId.toString()),
        ).use { c ->
            while (c.moveToNext()) {
                out.add(StoredMessage(c.getString(0), c.getString(1), decodeMediaJobs(c.getString(2)), if (c.isNull(3)) null else c.getString(3), c.getInt(4) != 0, c.getInt(5), dk.ternedal.modelrig.logic.CloudAnswer.fromStored(if (c.isNull(6)) null else c.getString(6), c.getString(0), c.getString(1))))
            }
        }
        return out
    }

    /**
     * Atomically persist a completed spoken turn in the intended conversation.
     * A failed second insert rolls back the first; a removed conversation gets
     * no orphan records. Empty turns do not update conversation recency.
     */
    /**
     * U1-S3e: [userMessageId] names the transcript as the rig records it (the client's id) and
     * the reply under its derived id, so the next sync finds both under the same ids. Null:
     * unrecorded, as before.
     */
    /** What [addCompletedVoiceTurn] did (U1-S3e rev. 1, review P2.2). */
    enum class VoiceSave {
        /** At least one of the turn's messages is stored now. */
        SAVED,
        /** Every message of the turn was already there (a sync brought it from the rig). */
        ALREADY_THERE,
        /** Nothing stored: nothing to store, the conversation is gone or deleted on the rig. */
        NOT_SAVED,
    }

    fun addCompletedVoiceTurn(convId: Long, transcript: String, reply: String, userMessageId: String? = null, cloud: dk.ternedal.modelrig.logic.CloudAnswer? = null): VoiceSave = storing {
        if (transcript.isBlank() && reply.isBlank()) return VoiceSave.NOT_SAVED
        val db = writableDatabase
        db.beginTransaction()
        try {
            // U1-S3c (P2.2 on #2629): nothing is written to a conversation deleted on the rig.
            db.rawQuery("SELECT 1 FROM conversation WHERE id=? AND rig_deleted_at IS NULL", arrayOf(convId.toString())).use {
                if (!it.moveToFirst()) {
                    db.setTransactionSuccessful()
                    return VoiceSave.NOT_SAVED
                }
            }
            val now = System.currentTimeMillis()
            var inserted = 0
            var present = 0
            val ids = userMessageId?.let { it to dk.ternedal.modelrig.net.ConversationClient.replyMessageId(it) }
            for ((role, content) in listOf("user" to transcript, "assistant" to reply)) {
                if (content.isBlank()) continue
                val clientId = ids?.let { if (role == "user") it.first else it.second }
                // A sync that already brought this message from the rig keeps it (same id).
                if (clientId != null && db.rawQuery(
                        "SELECT 1 FROM message WHERE conv_id=? AND client_id=?", arrayOf(convId.toString(), clientId),
                    ).use { it.moveToFirst() }
                ) { present++; continue }
                db.insertOrThrow("message", null, ContentValues().apply {
                    put("conv_id", convId)
                    put("role", role)
                    put("content", content)
                    put("created_at", now)
                    if (clientId != null) put("client_id", clientId)
                    if (role == "assistant" && cloud != null) put("cloud", cloud.storedFor(content))
                })
                inserted++
            }
            if (inserted > 0) {
                db.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf(now, convId))
            }
            db.setTransactionSuccessful()
            when {
                inserted > 0 -> VoiceSave.SAVED
                present > 0 -> VoiceSave.ALREADY_THERE
                else -> VoiceSave.NOT_SAVED
            }
        } finally {
            db.endTransaction()
        }
    }

    /**
     * U1-S3e rev. 1 (review P2.1): removes [convId] only if it holds no message, in one
     * statement under the lock every write takes, so a sync that brings the rig's messages
     * cannot land between the check and the delete. True if it was removed.
     */
    /** P2.1 on #2671: whether [clientId] in [convId] may be sent again: saved here, and never marked. */
    fun mayRepeat(convId: Long?, clientId: String): Boolean = convId != null && synchronized(persistLock) {
        readableDatabase.rawQuery(
            "SELECT 1 FROM message WHERE conv_id=? AND client_id=? AND role='user' AND repeatable=1 LIMIT 1",
            arrayOf(convId.toString(), clientId),
        ).use { it.moveToFirst() }
    }

    /**
     * P2.1 on #2668: a user message about to be sent as an unrecorded tool turn is marked as
     * never to be sent again. False when no such row is there, or the conversation is read-only
     * (read under the same lock as the write).
     */
    fun markNotRepeatable(convId: Long, clientId: String): Boolean = synchronized(persistLock) {
        writableDatabase.update(
            "message", ContentValues().apply { put("repeatable", 0) },
            "conv_id=? AND client_id=? AND role='user' " +
                "AND EXISTS (SELECT 1 FROM conversation WHERE id=conv_id AND rig_deleted_at IS NULL)",
            arrayOf(convId.toString(), clientId),
        ) == 1
    }

    /** U1-S3e rev. 4: whether [convId] holds a message with [clientId] (a receipt's check). */
    fun hasClientMessage(convId: Long, clientId: String): Boolean =
        readableDatabase.rawQuery(
            "SELECT 1 FROM message WHERE conv_id=? AND client_id=? LIMIT 1", arrayOf(convId.toString(), clientId),
        ).use { it.moveToFirst() }

    fun deleteConversationIfEmpty(convId: Long): Boolean = storing {
        writableDatabase.compileStatement(
            "DELETE FROM conversation WHERE id=? AND NOT EXISTS (SELECT 1 FROM message WHERE conv_id=?)",
        ).use { st ->
            st.bindLong(1, convId)
            st.bindLong(2, convId)
            st.executeUpdateDelete() > 0
        }
    }

    /** The messages as they are shown (an interrupted reply with its line): for sharing, export and the import's check. */
    fun loadMessages(convId: Long): List<Pair<String, String>> {
        val out = mutableListOf<Pair<String, String>>()
        readableDatabase.rawQuery(
            "SELECT role, content, provisional FROM message WHERE conv_id=? ORDER BY id ASC",
            arrayOf(convId.toString()),
        ).use { c ->
            while (c.moveToNext()) {
                val (text, note) = dk.ternedal.modelrig.logic.InterruptedReply.split(c.getString(0), c.getString(1), c.getInt(2))
                out.add(c.getString(0) to dk.ternedal.modelrig.logic.InterruptedReply.shown(text, note))
            }
        }
        return out
    }

    /** The last of [loadMessages] alone: the line in the list, which beside the chat is read at every turn. */
    fun lastMessage(convId: Long): String? = readableDatabase.rawQuery(
        "SELECT role, content, provisional FROM message WHERE conv_id=? ORDER BY id DESC LIMIT 1",
        arrayOf(convId.toString()),
    ).use { c ->
        if (!c.moveToFirst()) return null
        val (text, note) = dk.ternedal.modelrig.logic.InterruptedReply.split(c.getString(0), c.getString(1), c.getInt(2))
        dk.ternedal.modelrig.logic.InterruptedReply.shown(text, note)
    }

    /**
     * U5-V6c: for each conversation with a match, [line] of its newest message that has one (null
     * from [line]: no match). Compared in Kotlin: SQLite's own LIKE folds case for a-z only, and
     * reads % and _ as wildcards. [stop] is asked before each row.
     */
    fun searchMessages(stop: () -> Boolean = { false }, line: (String) -> String?): Map<Long, String> {
        val out = HashMap<Long, String>()
        readableDatabase.rawQuery("SELECT conv_id, role, content, provisional FROM message ORDER BY id DESC", null).use { c ->
            while (!stop() && c.moveToNext()) {
                val id = c.getLong(0)
                if (id in out) continue
                // The line about an interrupted reply is this phone's, not something that was said.
                line(dk.ternedal.modelrig.logic.InterruptedReply.split(c.getString(1), c.getString(2), c.getInt(3)).first)?.let { out[id] = it }
            }
        }
        return out
    }

    fun listConversations(): List<ConvMeta> {
        val out = mutableListOf<ConvMeta>()
        val cloud = cloudAnswered(null)
        readableDatabase.rawQuery(
            "SELECT id, title, source, model, updated_at, rig_deleted_at FROM conversation ORDER BY updated_at DESC",
            null,
        ).use { c ->
            while (c.moveToNext()) out.add(
                ConvMeta(c.getLong(0), c.getString(1), c.getString(2), c.getString(3), c.getLong(4), if (c.isNull(5)) null else c.getLong(5), c.getLong(0) in cloud),
            )
        }
        return out
    }

    fun latestConversationId(): Long? =
        readableDatabase.rawQuery(
            "SELECT id FROM conversation ORDER BY updated_at DESC LIMIT 1", null,
        ).use { c -> if (c.moveToFirst()) c.getLong(0) else null }

    /** What the start screen offers to go on with (U5-V4b). */
    data class Continue(val id: Long, val title: String)

    /**
     * The conversation used last that can be gone on with, other than [except]: one with something
     * said in it, and not one the rig has reported deleted, where nothing can be sent.
     */
    fun toContinue(except: Long?): Continue? =
        readableDatabase.rawQuery(
            "SELECT id, title FROM conversation c WHERE rig_deleted_at IS NULL AND id IS NOT ? " +
                "AND EXISTS (SELECT 1 FROM message m WHERE m.conv_id=c.id) ORDER BY updated_at DESC, id DESC LIMIT 1",
            arrayOf((except ?: -1L).toString()),
        ).use { c -> if (c.moveToFirst()) Continue(c.getLong(0), c.getString(1)) else null }

    /** Whether [offer] still is what the card said: here, under that name, and possible to go on with. */
    fun canContinue(offer: Continue): Boolean =
        readableDatabase.rawQuery(
            "SELECT 1 FROM conversation c WHERE id=? AND title=? AND rig_deleted_at IS NULL " +
                "AND EXISTS (SELECT 1 FROM message m WHERE m.conv_id=c.id)",
            arrayOf(offer.id.toString(), offer.title),
        ).use { it.moveToFirst() }

    /** U5-V6a: the conversations (or just [only]) with a mark that a reopened message would show too. */
    private fun cloudAnswered(only: Long?): Set<Long> {
        val found = HashSet<Long>()
        readableDatabase.rawQuery(
            "SELECT conv_id, cloud, role, content FROM message WHERE cloud IS NOT NULL" + if (only == null) "" else " AND conv_id=$only", null,
        ).use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                if (id !in found && dk.ternedal.modelrig.logic.CloudAnswer.fromStored(c.getString(1), c.getString(2), c.getString(3)) != null) found.add(id)
            }
        }
        return found
    }

    fun conversationMeta(convId: Long): ConvMeta? {
        val cloud = cloudAnswered(convId)
        return readableDatabase.rawQuery(
            "SELECT id, title, source, model, updated_at, rig_deleted_at FROM conversation WHERE id=?",
            arrayOf(convId.toString()),
        ).use { c ->
            if (c.moveToFirst()) ConvMeta(c.getLong(0), c.getString(1), c.getString(2), c.getString(3), c.getLong(4), if (c.isNull(5)) null else c.getLong(5), c.getLong(0) in cloud) else null
        }
    }

    /** U1-S3c: whether the rig has reported this conversation deleted (read-only here). */
    fun isRigDeleted(convId: Long?): Boolean = convId != null &&
        readableDatabase.rawQuery("SELECT rig_deleted_at FROM conversation WHERE id=?", arrayOf(convId.toString())).use { c ->
            c.moveToFirst() && !c.isNull(0)
        }

    /** U1-S3c: a turn on this conversation was answered 410 by the rig it is bound to. */
    fun markRigDeleted(convId: Long, rigKey: String): Boolean = storing {
        writableDatabase.compileStatement(
            "UPDATE conversation SET rig_deleted_at=? WHERE id=? AND rig_key=? AND rig_deleted_at IS NULL",
        ).use { st ->
            st.bindLong(1, System.currentTimeMillis()); st.bindLong(2, convId); st.bindString(3, rigKey)
            st.executeUpdateDelete() > 0
        }
    }

    /**
     * Removes the conversation here and, in the same transaction, remembers it as removed, so no
     * sync brings it back and the next one deletes it on the rig. Returns it with its rig when
     * one is known to have it (bound, and not already deleted there), for an attempt at once.
     */
    fun deleteConversation(convId: Long): dk.ternedal.modelrig.logic.ConversationSync.Removed? = storing {
        val db = writableDatabase
        db.beginTransaction()
        try {
            val (ref, onRig) = db.rawQuery("SELECT ref, rig_key, rig_deleted_at FROM conversation WHERE id=?", arrayOf(convId.toString())).use { c ->
                if (!c.moveToFirst() || c.isNull(0) || c.getString(0).isEmpty()) null to null
                else c.getString(0) to (if (!c.isNull(1) && c.isNull(2)) c.getString(1) else null)
            }
            if (ref != null) db.execSQL("INSERT OR IGNORE INTO removed_conversation(ref) VALUES(?)", arrayOf<Any>(ref))
            writableDatabase.delete("conversation", "id=?", arrayOf(convId.toString()))
            db.setTransactionSuccessful()
            if (ref != null && onRig != null) dk.ternedal.modelrig.logic.ConversationSync.Removed(ref, onRig) else null
        } finally {
            db.endTransaction()
        }
    }

    /**
     * Removes every conversation the rig has said is deleted (Anders 24/12: "Slet" also removes the
     * copy on the other devices), and remembers them like the user's own deletes. Only the rig's
     * own word made the mark, so nothing is asked again. Returns their ids here.
     *
     * Run after every pull. With nothing marked it writes nothing, so the open history is not read
     * and searched again for it; a mark made after that look goes the next time.
     */
    fun removeDeletedOnRig(): List<Long> =
        if (markedDeletedOnRig(writableDatabase).isEmpty()) emptyList() else storing { removeMarked() }

    private fun markedDeletedOnRig(db: SQLiteDatabase): List<Long> =
        db.rawQuery("SELECT id FROM conversation WHERE rig_deleted_at IS NOT NULL", null)
            .use { c -> buildList { while (c.moveToNext()) add(c.getLong(0)) } }

    private fun removeMarked(): List<Long> {
        val db = writableDatabase
        db.beginTransaction()
        return try {
            val ids = markedDeletedOnRig(db)
            if (ids.isNotEmpty()) {
                db.execSQL("INSERT OR IGNORE INTO removed_conversation(ref) SELECT ref FROM conversation WHERE rig_deleted_at IS NOT NULL AND ref <> ''")
                db.execSQL("DELETE FROM conversation WHERE rig_deleted_at IS NOT NULL")
            }
            db.setTransactionSuccessful()
            ids
        } finally {
            db.endTransaction()
        }
    }

    private fun isRemovedHere(db: SQLiteDatabase, ref: String): Boolean =
        db.rawQuery("SELECT 1 FROM removed_conversation WHERE ref=?", arrayOf(ref)).use { it.moveToFirst() }

    fun renameConversation(convId: Long, newTitle: String) {
        writableDatabase.update(
            "conversation",
            ContentValues().apply { put("title", newTitle.take(80)) },
            "id=?", arrayOf(convId.toString()),
        )
        historyStored()
    }

    // ---- presets (saved system instructions per source, for quick-switch) ----

    fun savePreset(source: String, name: String, prompt: String): Long {
        return writableDatabase.insert("preset", null, ContentValues().apply {
            put("source", source)
            put("name", name.take(40))
            put("prompt", prompt)
            put("created_at", System.currentTimeMillis())
        })
    }

    fun listPresets(source: String): List<PresetMeta> {
        val out = mutableListOf<PresetMeta>()
        readableDatabase.rawQuery(
            "SELECT id, source, name, prompt FROM preset WHERE source=? ORDER BY created_at DESC",
            arrayOf(source),
        ).use { c ->
            while (c.moveToNext()) out.add(PresetMeta(c.getLong(0), c.getString(1), c.getString(2), c.getString(3)))
        }
        return out
    }

    fun deletePreset(id: Long) {
        writableDatabase.delete("preset", "id=?", arrayOf(id.toString()))
    }

    // ---- rig profiles (named server-url + device-token pairs, for quick-switch
    // between e.g. "Hjemme" and "Arbejde" without re-pairing each time) ----

    data class RigProfile(val id: Long, val name: String, val serverUrl: String, val deviceToken: String)

    private data class StoredRigProfile(
        val id: Long,
        val name: String,
        val serverUrl: String,
        val rawToken: String,
    )

    fun saveRigProfile(name: String, serverUrl: String, deviceToken: String): Long {
        return writableDatabase.insert("rig_profile", null, ContentValues().apply {
            put("name", name.take(40))
            put("server_url", serverUrl)
            // Encrypted at rest (Crypto = Keystore AES-GCM). The column type is
            // unchanged; it now holds ciphertext instead of the raw token.
            put("device_token", Crypto.encrypt(deviceToken))
            put("created_at", System.currentTimeMillis())
        })
    }

    fun listRigProfiles(): List<RigProfile> {
        val db = writableDatabase
        db.beginTransaction()
        try {
            val stored = mutableListOf<StoredRigProfile>()
            db.rawQuery(
                "SELECT id, name, server_url, device_token FROM rig_profile ORDER BY created_at DESC",
                null,
            ).use { c ->
                while (c.moveToNext()) {
                    stored.add(
                        StoredRigProfile(
                            id = c.getLong(0),
                            name = c.getString(1),
                            serverUrl = c.getString(2),
                            rawToken = c.getString(3),
                        ),
                    )
                }
            }

            val out = ArrayList<RigProfile>(stored.size)
            for (profile in stored) {
                when (
                    val resolved = RigProfileTokenResolver.resolve(
                        raw = profile.rawToken,
                        decrypt = Crypto::decrypt,
                        encrypt = Crypto::encrypt,
                    )
                ) {
                    is RigProfileTokenResolution.Ready ->
                        out.add(RigProfile(profile.id, profile.name, profile.serverUrl, resolved.token))

                    is RigProfileTokenResolution.Migration -> {
                        // The encrypted replacement MUST be committed before the
                        // plaintext token can leave this method. A failed Keystore
                        // operation or a missing row aborts and rolls back the whole
                        // read instead of quietly using a cleartext credential.
                        val updated = db.update(
                            "rig_profile",
                            ContentValues().apply { put("device_token", resolved.envelope) },
                            "id=?",
                            arrayOf(profile.id.toString()),
                        )
                        check(updated == 1) {
                            "Rig profile ${profile.id} disappeared during credential migration"
                        }
                        out.add(RigProfile(profile.id, profile.name, profile.serverUrl, resolved.token))
                    }

                    RigProfileTokenResolution.Invalid ->
                        // Corrupt/current ciphertext or an old envelope whose key
                        // was lost is never exposed as plaintext. Keep the profile
                        // visible so the user can remove it or pair it again.
                        out.add(RigProfile(profile.id, profile.name, profile.serverUrl, ""))
                }
            }

            db.setTransactionSuccessful()
            return out
        } finally {
            db.endTransaction()
        }
    }

    fun deleteRigProfile(id: Long) {
        writableDatabase.delete("rig_profile", "id=?", arrayOf(id.toString()))
    }

    /** A write to the history: under [persistLock], and told to [historyChanges] once it is over, whatever came of it. */
    private inline fun <T> storing(write: () -> T): T =
        try { synchronized(persistLock) { write() } } finally { historyStored() }

    companion object {
        private val stored = MutableStateFlow(0L)

        /**
         * U5-V6c: counts the writes to the history (conversations and their messages) in this
         * process. It belongs to no screen: a write that ends after its screen was closed is
         * still seen by the next one.
         */
        val historyChanges: StateFlow<Long> = stored.asStateFlow()

        private fun historyStored() = stored.update { it + 1 }

        /**
         * The schema version the released app (2.0.21) writes and can open. Raising it
         * makes every older app version crash on this database; do that only together
         * with a plan for going back (see [ensureMediaJobsColumn]).
         */
        const val SCHEMA_VERSION = 3
        private const val CONVERSATION_REF_COLUMN_SQL = "ALTER TABLE conversation ADD COLUMN ref TEXT"
        private const val RIG_SEQ_COLUMN_SQL = "ALTER TABLE conversation ADD COLUMN rig_seq INTEGER NOT NULL DEFAULT 0"
        private const val CLIENT_ID_COLUMN_SQL = "ALTER TABLE message ADD COLUMN client_id TEXT"
        private val CONVERSATION_REF = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

        fun isConversationRef(value: String?): Boolean = value != null && CONVERSATION_REF.matches(value)

        /** A fresh conversation ref: canonical lowercase UUID (java.util.UUID prints lowercase). */
        fun newConversationRef(): String = java.util.UUID.randomUUID().toString().lowercase()

        private const val MEDIA_JOBS_COLUMN_SQL =
            "ALTER TABLE message ADD COLUMN media_jobs TEXT NOT NULL DEFAULT ''"
        private val JOB_ID = Regex("^[0-9a-f]{32}$")

        /**
         * Comma-separated; an image job is its bare id, a video job is `video:<id>`.
         * Only well-formed entries are written or read back; anything else is dropped.
         */
        fun encodeMediaJobs(refs: List<MediaJobRef>): String = refs
            .filter { JOB_ID.matches(it.jobId) }
            .distinctBy { it.jobId }
            .joinToString(",") { if (it.kind == MediaJobRef.Kind.VIDEO) "video:" + it.jobId else it.jobId }

        fun decodeMediaJobs(stored: String?): List<MediaJobRef> = stored.orEmpty().split(',')
            .mapNotNull { entry ->
                val (kind, id) = if (entry.startsWith("video:")) MediaJobRef.Kind.VIDEO to entry.removePrefix("video:")
                else MediaJobRef.Kind.IMAGE to entry
                if (JOB_ID.matches(id)) MediaJobRef(id, kind) else null
            }
            .distinctBy { it.jobId }
        private const val PRESET_TABLE_SQL =
            """CREATE TABLE IF NOT EXISTS preset(
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 source TEXT NOT NULL,
                 name TEXT NOT NULL,
                 prompt TEXT NOT NULL,
                 created_at INTEGER NOT NULL)"""
        private const val RIG_PROFILE_TABLE_SQL =
            """CREATE TABLE IF NOT EXISTS rig_profile(
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 name TEXT NOT NULL,
                 server_url TEXT NOT NULL,
                 device_token TEXT NOT NULL,
                 created_at INTEGER NOT NULL)"""
    }
}
