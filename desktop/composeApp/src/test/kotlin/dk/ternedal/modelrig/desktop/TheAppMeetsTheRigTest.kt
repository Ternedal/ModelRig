package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import dk.ternedal.modelrig.desktop.net.ChatMessage
import dk.ternedal.modelrig.desktop.net.ConversationClient
import dk.ternedal.modelrig.desktop.net.MemoryAnswer
import dk.ternedal.modelrig.desktop.net.PersonalMemoryClient
import dk.ternedal.modelrig.desktop.net.RememberedItem
import dk.ternedal.modelrig.desktop.net.ToolsClient
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.net.Socket
import java.nio.file.Files
import java.nio.file.Path
import kotlin.io.path.deleteIfExists
import kotlin.test.Test

/**
 * The desktop's own code, without its windows, led by `tests/support/apps_meet_the_rig.py` against the
 * real backend and worker. It asks, syncs, removes and remembers with what the app uses for it, and says what
 * the app would then show. It judges nothing; the script does. The script also pairs it: the app's own
 * button is refused by a rig with an admin key, as on the day. Without
 * KALIV_MEETS_THE_RIG (host:port of the script) there is nobody to lead it, and it does nothing.
 */
class TheAppMeetsTheRigTest {
    private val model = "qwen2.5-coder:7b"
    private lateinit var url: String
    private var token = ""
    private val file: Path = Files.createTempFile("meets-the-rig", ".db")
    private var db = DesktopChatDb(file.toString())
    private val rigKey get() = DesktopChatTurn.rigKeyFor(DesktopChatTurn.RIG_CHAT_PATH, token)
    private val shownMemories = HashMap<String, RememberedItem>()

    @Test
    fun itDoesWhatItIsTold() {
        val (host, port) = System.getenv("KALIV_MEETS_THE_RIG")?.split(":") ?: return
        Socket(host, port.toInt()).use { socket ->
            val out = socket.getOutputStream().bufferedWriter()
            fun tell(what: JsonElement) { out.write(what.toString()); out.write("\n"); out.flush() }
            tell(JsonPrimitive("pc"))
            for (line in socket.getInputStream().bufferedReader().lineSequence()) {
                val asked = Json.parseToJsonElement(line).jsonObject
                tell(runCatching { act(asked) }.getOrElse { e -> buildJsonObject { put("failed", "${e::class.simpleName}: ${e.message}") } })
            }
        }
        db.close()
        file.deleteIfExists()
    }

    private fun act(asked: JsonObject): JsonElement {
        fun word(key: String) = asked.getValue(key).jsonPrimitive.content
        return when (val what = word("do")) {
            "pair" -> { url = word("url"); token = word("token"); said("paired") }
            "press pair" -> { ToolsClient(word("url"), null).pair("Kaliv Desktop"); said("paired") }
            "restart" -> { db.close(); db = DesktopChatDb(file.toString()); shown() }
            "ask" -> ask(asked["ref"]?.jsonPrimitive?.content, word("text"))
            "sync" -> { sync(); shown() }
            "remove" -> {
                val removed = checkNotNull(db.deleteConversation(here(word("ref")))) { "not the rig's" }
                buildJsonObject { put("on_the_rig_too", ConversationSync.deletedNow(ConversationClient(url, token), removed, rigKey)) }
            }
            "memories" -> memories()
            "correct" -> answer(PersonalMemoryClient(url, token).correct(seen(word("value")), word("to"))) { said(it.value) }
            "forget" -> answer(PersonalMemoryClient(url, token).forget(seen(word("value")))) { said("forgotten") }
            else -> error("nobody knows $what")
        }
    }

    private fun said(what: String) = buildJsonObject { put("said", what) }
    private fun here(ref: String) = db.listConversations().first { db.conversationRef(it.id) == ref }.id
    private fun seen(value: String) = checkNotNull(shownMemories[value]) { "$value is not shown" }
    private fun <T> answer(got: MemoryAnswer<T>, good: (T) -> JsonElement): JsonElement = when (got) {
        is MemoryAnswer.Ok -> good(got.value)
        is MemoryAnswer.No -> buildJsonObject { put("no", got.problem.name) }
    }

    /** One turn as the chat sends it: kept here first, then the shared turn, then the reply under its own id. */
    private fun ask(ref: String?, text: String): JsonElement {
        val id = ref?.let(::here) ?: db.newConversation("rig", model, ConversationClient.titleFor(text))
        val message = ConversationClient.newMessageId()
        val history = db.loadMessages(id).map { ChatMessage(it.role, it.content) } + ChatMessage("user", text)
        check(db.addMessage(id, "user", text, clientId = message)) { "not kept here" }
        val config = KalivChatTurnConfig(
            localUrl = url, localPath = DesktopChatTurn.RIG_CHAT_PATH, localModel = model, deviceToken = token,
            cloudKey = "", cloudModel = "", localSystem = "", cloudSystem = "", preferLocal = true,
            autoCloudFallback = false, toolsMode = false, ragMode = false, ragSourceFilter = null,
        )
        val got = StringBuilder()
        DesktopChatTurn.run(config, db.conversationRef(id), message, text, history,
            binding = { db.bindingOf(id) }, bind = { db.bindRig(id, it) }) { _, part -> got.append(part) }
        check(db.addMessage(id, "assistant", got.toString(), clientId = ConversationClient.replyMessageId(message))) { "the reply is not kept here" }
        return buildJsonObject { put("ref", checkNotNull(db.conversationRef(id))); put("said", got.toString()) }
    }

    private fun sync() {
        ConversationSync.pull(ConversationClient(url, token), db.syncLocal(), checkNotNull(rigKey))
        db.removeDeletedOnRig()
    }

    /** Every conversation that is on this pc: {ref: [[role, text], ...]}. */
    private fun shown(): JsonElement = JsonObject(db.listConversations().associate { one ->
        db.conversationRef(one.id).orEmpty() to JsonArray(db.loadMessages(one.id).map { JsonArray(listOf(JsonPrimitive(it.role), JsonPrimitive(it.content))) })
    })

    private fun memories(): JsonElement = answer(PersonalMemoryClient(url, token).page("")) { page ->
        shownMemories.clear()
        page.items.associateByTo(shownMemories) { it.value }
        JsonArray(page.items.map { JsonPrimitive(it.value) })
    }
}
