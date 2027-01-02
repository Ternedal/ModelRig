package dk.ternedal.modelrig.logic

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.net.CloudClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Review 6584849832 of #2817: read off the wire, with the settings as the app stores them. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class TurnMessagesTest {
    private val store = TokenStore(ApplicationProvider.getApplicationContext<Context>())
    private val rig = MockWebServer()
    private val cloud = MockWebServer()
    private val conversation = listOf("user" to "FØR", "assistant" to "SVAR", "user" to "NU")

    @Before
    fun setUp() {
        store.rigSystem = " KUN-RIGGEN "
        store.cloudSystem = " KUN-SKYEN "
        rig.start()
        cloud.start()
    }

    @After
    fun tearDown() {
        rig.shutdown()
        cloud.shutdown()
    }

    private fun answer(text: String) = MockResponse().setBody(
        """{"message":{"role":"assistant","content":"$text"},"done":false}""" + "\n" + """{"done":true}""" + "\n",
    )

    private fun turn(messages: TurnMessages): Boolean = RecordedRigTurn.run(
        target = RecordedRigTurn.Target(rig.url("/").toString(), "t"),
        conversationRef = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", userMessageId = "11111111-2222-4333-8444-555555555555", userText = "NU", model = "m",
        binding = { RecordedRigTurn.Binding.Unbound }, bind = { true },
        stop = RecordedRigTurn.Stop(), optedIn = { true },
        chat = { client, recorded, register, onEmit ->
            client.chatStream("m", messages.chosen, registerCall = register, record = recorded, onDelta = { onEmit() })
        },
        cloud = { register ->
            CloudClient("k", cloud.url("/").toString()).chatStream("m", messages.cloud, registerCall = register, onDelta = CloudWords(true, {}, {}))
        },
    )

    private fun MockWebServer.bodies() = List(requestCount) { takeRequest() }
        .filter { it.path.orEmpty().endsWith("/chat") }.map { it.body.readUtf8() }

    private fun messages(body: String) = JSONObject(body).getJSONArray("messages").let { all ->
        List(all.length()) { all.getJSONObject(it).getString("role") to all.getJSONObject(it).getString("content") }
    }

    @Test
    fun theCloudThatStepsInForADeadRigIsGivenItsOwnInstructions() {
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) = MockResponse().setResponseCode(500)
        }
        cloud.enqueue(answer("hej"))
        assertTrue("the cloud stepped in", turn(TurnMessages.of(store, useCloud = false, conversation)))
        val sent = cloud.bodies().single()
        assertFalse(sent, "KUN-RIGGEN" in sent || "FØR" in sent || "SVAR" in sent)
        assertEquals(listOf("system" to KalivPersona.forCloud("KUN-SKYEN"), "user" to "NU"), messages(sent))
    }

    @Test
    fun aRigThatAnswersIsGivenTheRigsAndTheCloudNothing() {
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) =
                if (request.path.orEmpty().endsWith("/chat")) answer("hej") else MockResponse().setResponseCode(404)
        }
        assertFalse(turn(TurnMessages.of(store, useCloud = false, conversation)))
        assertEquals(listOf("system" to "KUN-RIGGEN") + conversation, messages(rig.bodies().single()))
        assertEquals(0, cloud.requestCount)
    }

    @Test
    fun theChosenSourceDecidesWhoseInstructionsTheTurnCarries() {
        assertEquals("KUN-RIGGEN", TurnMessages.of(store, useCloud = false, conversation).system)
        val chosen = TurnMessages.of(store, useCloud = true, conversation)
        assertEquals("KUN-SKYEN", chosen.system)
        assertEquals(chosen.cloud, chosen.chosen)
    }

    @Test
    fun aLongConversationIsCutFromTheFrontAndTheInstructionsStay() {
        val many = List(50) { "user" to "$it" }
        assertEquals(listOf("system" to "KUN-RIGGEN") + many.takeLast(20), TurnMessages.of(store, false, many).chosen)
        val long = List(5) { "user" to "$it".repeat(10_000) }
        assertEquals(listOf("system" to "KUN-SKYEN") + long.takeLast(2), TurnMessages.of(store, false, long).cloud)
        val atTheLimit = listOf("user" to "a".repeat(12_000), "user" to "b".repeat(12_000)) // 24,000 together
        assertEquals(atTheLimit, TurnMessages.of(store, false, atTheLimit).chosen.drop(1))
        val oneOver = listOf("user" to "a".repeat(12_001), atTheLimit[1])
        assertEquals(atTheLimit.drop(1), TurnMessages.of(store, false, oneOver).chosen.drop(1))
        val one = listOf("user" to "x".repeat(30_000))
        assertEquals("the question itself is never cut", one, TurnMessages.of(store, false, one).cloud.drop(1))
    }
}
