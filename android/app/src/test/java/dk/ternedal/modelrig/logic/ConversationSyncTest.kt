package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * Unified U1-S3b: conversations and messages on the rig that this phone lacks appear on
 * it, once; what it already holds (by client id) is not added twice. The real client
 * against a MockWebServer that serves a small rig; the phone's database is a fake.
 */
class ConversationSyncTest {
    private lateinit var server: MockWebServer
    private val me = "phone"
    private val windows = "windows"
    private val convA = "aaaaaaaa-0000-4000-8000-000000000001"
    private val convB = "bbbbbbbb-0000-4000-8000-000000000002"

    // conversation id -> its messages (seq, role, content, device)
    private val rig = linkedMapOf<String, MutableList<JSONObject>>()
    private var available = true
    private var gone = mutableSetOf<String>()

    private class FakeLocal : ConversationSync.Local {
        val convs = mutableMapOf<Long, String>() // id -> ref
        val seqs = mutableMapOf<Long, Long>()
        val msgs = mutableMapOf<Long, MutableList<Pair<String, String>>>()
        val ids = mutableMapOf<Long, MutableSet<String>>()
        private var next = 1L
        override fun byRef(ref: String) = convs.entries.firstOrNull { it.value == ref }?.key
        override fun create(ref: String, title: String, source: String, model: String): Long {
            val id = next++; convs[id] = ref; msgs[id] = mutableListOf(); return id
        }
        override fun clientIds(convId: Long): Set<String> = ids[convId].orEmpty()
        fun hold(convId: Long, role: String, content: String, clientId: String) {
            msgs.getOrPut(convId) { mutableListOf() }.add(role to content)
            ids.getOrPut(convId) { mutableSetOf() }.add(clientId)
        }
        override fun rigSeq(convId: Long) = seqs[convId] ?: 0L
        override fun addFromRig(convId: Long, messages: List<ConversationClient.RemoteMessage>, lastSeq: Long) {
            msgs.getOrPut(convId) { mutableListOf() }.addAll(messages.map { it.role to it.content })
            ids.getOrPut(convId) { mutableSetOf() }.addAll(messages.map { it.clientMessageId })
            seqs[convId] = maxOf(seqs[convId] ?: 0L, lastSeq)
        }
    }

    private var nextId = 1
    private fun msg(conv: String, role: String, content: String, device: String): String {
        val list = rig.getOrPut(conv) { mutableListOf() }
        val id = "cccccccc-0000-4000-8000-%012d".format(nextId++)
        list.add(JSONObject().put("seq", list.size + 1).put("role", role).put("content", content)
            .put("device_id", device).put("client_message_id", id))
        return id
    }

    @Before
    fun setUp() {
        server = MockWebServer().apply {
            dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path.orEmpty()
                    if (!available) return MockResponse().setResponseCode(404)
                    if (path.startsWith("/api/v1/conversations?")) {
                        val arr = JSONArray()
                        rig.forEach { (id, m) -> arr.put(JSONObject().put("id", id).put("title", "T $id").put("source", "rig").put("model", "qwen").put("last_seq", m.size)) }
                        return MockResponse().setBody(JSONObject().put("conversations", arr).put("has_more", false).toString())
                    }
                    val m = Regex("/api/v1/conversations/([0-9a-f-]+)/messages\\?after_seq=(\\d+)&limit=(\\d+)").find(path)
                        ?: return MockResponse().setResponseCode(404)
                    val id = m.groupValues[1]
                    if (id in gone) return MockResponse().setResponseCode(410)
                    val after = m.groupValues[2].toLong()
                    val limit = 2 // small pages, so paging is exercised
                    val all = rig[id].orEmpty().filter { it.getLong("seq") > after }
                    val page = all.take(limit)
                    val arr = JSONArray(); page.forEach { arr.put(it) }
                    return MockResponse().setBody(
                        JSONObject().put("messages", arr).put("has_more", all.size > limit)
                            .put("next_after_seq", page.lastOrNull()?.getLong("seq") ?: after).toString(),
                    )
                }
            }
            start()
        }
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun client() = ConversationClient(server.url("/").toString(), "t")

    // The journey O2 is for: Windows starts a conversation, the phone opens its list.
    @Test
    fun aConversationFromAnotherDeviceAppearsOnce() {
        msg(convA, "user", "Hvor skal vi hen?", windows)
        msg(convA, "assistant", "Bornholm", windows)
        msg(convA, "user", "Hvornår?", windows)
        val local = FakeLocal()
        val r = ConversationSync.pull(client(), local)
        assertEquals(1, r.conversationsCreated)
        assertEquals(3, r.messagesAdded)
        val id = local.byRef(convA)!!
        assertEquals(listOf("user" to "Hvor skal vi hen?", "assistant" to "Bornholm", "user" to "Hvornår?"), local.msgs[id])

        assertEquals("a second sync adds nothing", ConversationSync.Result(0, 0), ConversationSync.pull(client(), local))
        msg(convA, "assistant", "I juli", windows)
        assertEquals(ConversationSync.Result(0, 1), ConversationSync.pull(client(), local))
        assertEquals("I juli", local.msgs[id]!!.last().second)
    }

    // The phone saved what it sent, with the client ids; the rig's copies are not added again.
    @Test
    fun whatThePhoneAlreadyHoldsIsNotAddedTwice() {
        val local = FakeLocal()
        val id = local.create(convB, "Min", "rig", "qwen")
        local.hold(id, "user", "fra telefonen", msg(convB, "user", "fra telefonen", me))
        local.hold(id, "assistant", "svar til telefonen", msg(convB, "assistant", "svar til telefonen", me))
        msg(convB, "user", "fra pc'en", windows)
        val r = ConversationSync.pull(client(), local)
        assertEquals(ConversationSync.Result(0, 1), r)
        assertEquals(listOf("user" to "fra telefonen", "assistant" to "svar til telefonen", "user" to "fra pc'en"), local.msgs[id])
        assertEquals(3L, local.rigSeq(id))
    }

    // A reply the rig recorded for this phone that never reached it (a cut-off stream):
    // the phone holds the question, not the answer, and the sync brings the answer.
    @Test
    fun aReplyThePhoneNeverReceivedArrives() {
        val local = FakeLocal()
        val id = local.create(convB, "Min", "rig", "qwen")
        local.hold(id, "user", "spørgsmål", msg(convB, "user", "spørgsmål", me))
        msg(convB, "assistant", "svaret der gik tabt", me)
        assertEquals(ConversationSync.Result(0, 1), ConversationSync.pull(client(), local))
        assertEquals("assistant" to "svaret der gik tabt", local.msgs[id]!!.last())
    }

    @Test
    fun noSyncWithoutTheRig() {
        msg(convA, "user", "x", windows)
        val local = FakeLocal()
        available = false
        assertEquals(ConversationSync.Result(0, 0), ConversationSync.pull(client(), local))
        assertTrue(local.convs.isEmpty())
        assertEquals("only the probe", 1, server.requestCount)
    }

    @Test
    fun aConversationDeletedMeanwhileIsSkipped() {
        msg(convA, "user", "x", windows)
        msg(convB, "user", "y", windows)
        gone.add(convA)
        val local = FakeLocal()
        val r = ConversationSync.pull(client(), local)
        assertEquals(ConversationSync.Result(1, 1), r)
        assertEquals(null, local.byRef(convA))
    }
}
