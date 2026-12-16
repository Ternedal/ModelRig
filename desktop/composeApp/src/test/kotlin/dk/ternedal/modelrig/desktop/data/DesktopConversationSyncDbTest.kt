package dk.ternedal.modelrig.desktop.data

import dk.ternedal.modelrig.desktop.net.ConversationClient.RemoteMessage
import java.nio.file.Files
import java.nio.file.Path
import kotlin.io.path.deleteIfExists
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** U1-S4: the desktop database as the local side of a sync from the rig (real SQLite). */
class DesktopConversationSyncDbTest {
    private val ref = "aaaaaaaa-0000-4000-8000-000000000001"

    @Test
    fun aConversationFromTheRigIsKeptUnderItsRigIdWithItsMessages() {
        withDatabase { db ->
            val local = db.syncLocal()
            assertNull(local.byRef(ref))
            val id = local.create(ref, "Ferie", "rig", "qwen")
            assertEquals(id, local.byRef(ref))
            assertEquals(ref, db.conversationRef(id))

            val u = "cccccccc-0000-4000-8000-000000000001"
            val a = "cccccccc-0000-4000-8000-000000000002"
            local.addFromRig(id, listOf(RemoteMessage(1, "user", "Hvor?", "phone", u), RemoteMessage(2, "assistant", "Bornholm", "phone", a)), 2)
            assertEquals(listOf("user" to "Hvor?", "assistant" to "Bornholm"), db.loadMessages(id).map { it.role to it.content })
            assertEquals(2L, local.rigSeq(id))
            assertEquals(setOf(u, a), local.clientIds(id))

            local.addFromRig(id, emptyList(), 1)
            assertEquals(2L, local.rigSeq(id), "never backwards")

            val mine = "dddddddd-0000-4000-8000-000000000003"
            db.addMessage(id, "user", "Hvornår?", clientId = mine)
            db.addMessage(id, "assistant", "uden id")
            assertEquals(setOf(u, a, mine), local.clientIds(id))
        }
    }

    private fun withDatabase(block: (DesktopChatDb) -> Unit) {
        val path = Files.createTempFile("modelrig-sync-", ".db")
        try {
            DesktopChatDb(path.toString()).use(block)
        } finally {
            path.deleteIfExists()
            Path.of("$path-journal").deleteIfExists()
            Path.of("$path-shm").deleteIfExists()
            Path.of("$path-wal").deleteIfExists()
        }
    }
}
