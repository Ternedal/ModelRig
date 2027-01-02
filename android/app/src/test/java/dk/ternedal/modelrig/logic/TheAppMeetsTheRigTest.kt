package dk.ternedal.modelrig.logic

import android.content.Context
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.MemoryAnswer
import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.net.PersonalMemoryClient
import dk.ternedal.modelrig.net.RememberedItem
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.net.Socket

/**
 * The phone's own code, without its screens, led by `tests/support/apps_meet_the_rig.py` against the
 * real backend and worker. It pairs, asks, syncs, removes and remembers with what the app uses for it,
 * and says what the app would then show. It judges nothing; the script does. Without
 * KALIV_MEETS_THE_RIG (host:port of the script) there is nobody to lead it, and it does nothing.
 * The desktop has one with the same name.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class TheAppMeetsTheRigTest {
    private val model = "qwen2.5-coder:7b"
    private lateinit var url: String
    private var token = ""
    private val context: Context = RuntimeEnvironment.getApplication()
    private var db = ChatDb(context)
    private val shownMemories = HashMap<String, RememberedItem>()

    @Test
    fun itDoesWhatItIsTold() {
        val (host, port) = System.getenv("KALIV_MEETS_THE_RIG")?.split(":") ?: return
        Socket(host, port.toInt()).use { socket ->
            val out = socket.getOutputStream().bufferedWriter()
            fun tell(what: String) { out.write(what); out.write("\n"); out.flush() }
            tell(JSONObject.quote("phone"))
            for (line in socket.getInputStream().bufferedReader().lineSequence()) {
                val asked = JSONObject(line)
                tell(runCatching { act(asked) }.getOrElse { e -> JSONObject().put("failed", "${e::class.simpleName}: ${e.message}") }.toString())
            }
        }
        db.close()
    }

    private fun act(asked: JSONObject): Any = when (val what = asked.getString("do")) {
        "pair" -> {
            url = asked.getString("url")
            val got = ModelRigClient(url).claimPairing(asked.getString("name"), asked.getString("code"))
            token = got.token
            JSONObject().put("device", got.deviceId)
        }
        "meet" -> { url = asked.getString("url"); said("met") }
        "restart" -> { db.close(); db = ChatDb(context); shown() }
        "ask" -> ask(if (asked.has("ref")) asked.getString("ref") else null, asked.getString("text"))
        "sync" -> { sync(); shown() }
        "remove" -> {
            val removed = checkNotNull(db.deleteConversation(here(asked.getString("ref")))) { "not the rig's" }
            JSONObject().put("on_the_rig_too", ConversationSync.deletedNow(ConversationClient(url, token), removed, ConversationSync.rigKey(token)))
        }
        "memories" -> memories()
        "correct" -> answer(PersonalMemoryClient(url, token).correct(seen(asked.getString("value")), asked.getString("to"))) { said(it.value) }
        "forget" -> answer(PersonalMemoryClient(url, token).forget(seen(asked.getString("value")))) { said("forgotten") }
        else -> error("nobody knows $what")
    }

    private fun said(what: String) = JSONObject().put("said", what)
    private fun here(ref: String) = db.listConversations().first { db.conversationRef(it.id) == ref }.id
    private fun seen(value: String) = checkNotNull(shownMemories[value]) { "$value is not shown" }
    private fun <T> answer(got: MemoryAnswer<T>, good: (T) -> Any): Any = when (got) {
        is MemoryAnswer.Ok -> good(got.value)
        is MemoryAnswer.No -> JSONObject().put("no", got.problem.name)
    }

    /** One turn as the chat sends it: kept here first, then the shared turn, then the reply under its own id. */
    private fun ask(ref: String?, text: String): Any {
        val id = ref?.let(::here) ?: db.newConversation("rig", model, text)
        val message = ConversationClient.newMessageId()
        val history = db.loadMessages(id) + ("user" to text)
        check(db.addMessage(id, "user", text, clientId = message)) { "not kept here" }
        val target = RecordedRigTurn.Target(url, token)
        val got = StringBuilder()
        RecordedRigTurn.run(
            target = target, conversationRef = db.conversationRef(id), userMessageId = message, userText = text, model = model,
            binding = { db.bindingOf(id) }, bind = { target.key != null && db.bindRig(id, target.key!!) },
            stop = RecordedRigTurn.Stop(), optedIn = { false },
            chat = { client, record, register, onEmit ->
                client.chatStream(model, history, registerCall = register, record = record) { onEmit(); got.append(it) }
            },
            cloud = null,
        )
        check(db.addMessage(id, "assistant", got.toString(), clientId = ConversationClient.replyMessageId(message))) { "the reply is not kept here" }
        return said(got.toString()).put("ref", db.conversationRef(id))
    }

    private fun sync() {
        ConversationSync.pull(ConversationClient(url, token), db.syncLocal(), checkNotNull(ConversationSync.rigKey(token)))
        db.removeDeletedOnRig()
    }

    /** Every conversation that is on this phone: {ref: [[role, text], ...]}. */
    private fun shown(): JSONObject = JSONObject().also { all ->
        db.listConversations().forEach { one ->
            all.put(db.conversationRef(one.id).orEmpty(), JSONArray(db.loadMessages(one.id).map { (role, text) -> JSONArray(listOf(role, text)) }))
        }
    }

    private fun memories(): Any = answer(PersonalMemoryClient(url, token).page("")) { page ->
        shownMemories.clear()
        page.items.associateByTo(shownMemories) { it.value }
        JSONArray(page.items.map { it.value })
    }
}
