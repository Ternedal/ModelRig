package dk.ternedal.modelrig.desktop.data

import java.nio.file.Files
import java.sql.DriverManager
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * U1-S3f-2 (as Android, #2649 rev. 2): a tool turn's reply row and its refusal note are one
 * write on the desktop: both or neither.
 */
class DesktopToolSaveDbTest {
    private fun rows(path: String, conv: Long): List<Pair<String, String>> =
        DriverManager.getConnection("jdbc:sqlite:$path").use { c ->
            c.prepareStatement("SELECT COALESCE(client_id,''), content FROM message WHERE conv_id=? AND role='assistant' ORDER BY id").use { ps ->
                ps.setLong(1, conv)
                ps.executeQuery().use { rs -> buildList { while (rs.next()) add(rs.getString(1) to rs.getString(2)) } }
            }
        }

    @Test
    fun theReplyAndItsNoteAreOneWrite() {
        val path = Files.createTempFile("modelrig-tool-save-", ".db").toString()
        val reply = "aaaaaaaa-0000-4000-8000-000000000002"
        DesktopChatDb(path).use { db ->
            val conv = db.newConversation("tools", "qwen", "t")
            // A note whose write fails takes the reply with it.
            DriverManager.getConnection("jdbc:sqlite:$path").use { c ->
                c.createStatement().execute(
                    "CREATE TRIGGER refuse_note BEFORE INSERT ON message WHEN NEW.content = 'Linje' BEGIN SELECT RAISE(ABORT, 'no'); END",
                )
            }
            runCatching { db.addReplyAndNote(conv, "Svar", "", reply, false, "Linje") }
            assertEquals(emptyList(), rows(path, conv), "neither row")
            DriverManager.getConnection("jdbc:sqlite:$path").use { c -> c.createStatement().execute("DROP TRIGGER refuse_note") }
            assertTrue(db.addReplyAndNote(conv, "Svar", "", reply, false, "Linje"))
            assertEquals(listOf(reply to "Svar", "" to "Linje"), rows(path, conv))
            // Written again (a sync brought the reply, or a retry): the reply is not doubled.
            assertTrue(db.addReplyAndNote(conv, "Svar", "", reply, false, null))
            assertEquals(2, rows(path, conv).size)
            // A conversation that is gone: nothing written, false.
            assertFalse(db.addReplyAndNote(987654L, "Svar", "", reply, false, "Linje"))
            // A note alone.
            val other = db.newConversation("tools", "qwen", "t")
            assertTrue(db.addReplyAndNote(other, null, "", null, false, "Linje"))
            assertEquals(listOf("" to "Linje"), rows(path, other))
            // After a failed write the connection is usable and committing again.
            db.addMessage(other, "assistant", "Efter")
            assertEquals(2, rows(path, other).size)
        }
        Files.deleteIfExists(java.nio.file.Path.of(path))
    }
}
