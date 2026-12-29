package dk.ternedal.modelrig.net

import dk.ternedal.modelrig.logic.CloudFailureText
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.net.UnknownHostException

/** A lost cloud connection is told as the cloud's, never "check that the rig runs" (#2725). */
class CloudConnectionExceptionTest {
    private fun failure(base: String, register: ((okhttp3.Call) -> Unit)? = null): Throwable? = runCatching {
        CloudClient("k", base).chatStream("m", listOf("user" to "hej"), registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, {}))
    }.exceptionOrNull()

    @Test
    fun `no connection to the cloud, through the real client`() {
        val server = MockWebServer()
        server.start()
        val base = server.url("/").toString()
        server.shutdown()
        val error = failure(base)
        assertTrue("$error", error is CloudConnectionException)
        assertFalse((error as CloudConnectionException).connected)
    }

    @Test
    fun `a connection the cloud drops, through the real client`() = MockWebServer().use { server ->
        repeat(4) { server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST)) }
        server.start()
        val error = failure(server.url("/").toString())
        assertTrue("$error", error is CloudConnectionException)
        assertTrue((error as CloudConnectionException).connected)
    }

    @Test
    fun `a stop the user asked for is not made into a cloud failure`() = MockWebServer().use { server ->
        server.start()
        val error = failure(server.url("/").toString()) { it.cancel() }
        assertTrue("$error", error is IOException)
        assertFalse("$error", error is CloudConnectionException)
    }

    @Test
    fun `each kind of failure is told apart`() {
        for (e in listOf(UnknownHostException("ollama.com"), ConnectException("x"), NoRouteToHostException("x"))) {
            assertFalse((CloudConnectionException.from(e, cancelled = false) as CloudConnectionException).connected)
        }
        val dropped = IOException("reset by 100.64.0.7")
        val told = CloudConnectionException.from(dropped, cancelled = false) as CloudConnectionException
        assertTrue(told.connected)
        assertSame(dropped, told.cause)
        assertFalse(told.message.orEmpty().contains("100.64"))
        val timeout = SocketTimeoutException("timeout")
        assertSame(timeout, CloudConnectionException.from(timeout, cancelled = false))
        assertSame(dropped, CloudConnectionException.from(dropped, cancelled = true))
        assertSame(told, CloudConnectionException.from(told, cancelled = false))
    }

    @Test
    fun `the sentences name the cloud and not the rig`() {
        assertEquals("Kan ikke få forbindelse til Ollama Cloud. Tjek telefonens internet.", CloudFailureText.connection(false))
        assertEquals("Forbindelsen til Ollama Cloud blev afbrudt. Prøv igen.", CloudFailureText.connection(true))
    }

    /** The mapping is private to a Compose file, so its order is read in the source. */
    @Test
    fun `the chat asks for it before the branches that name the rig`() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val body = source.substringAfter("private fun friendlyError(err: Throwable): String {").substringBefore("\n}\n")
        val cloud = body.indexOf("err is dk.ternedal.modelrig.net.CloudConnectionException ->")
        assertTrue("the cloud branch is missing", cloud >= 0)
        assertTrue(body.contains("CloudFailureText.connection(err.connected)"))
        for (rig in listOf("err is java.net.UnknownHostException", "err is java.io.IOException")) {
            assertTrue("$rig is asked first", cloud < body.indexOf(rig))
        }
    }
}
