package dk.ternedal.modelrig.net

import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * Answers one request with [status] and a body it declares as [declared] bytes long, sends
 * [sent] of them, and then holds the connection open without sending any more.
 *
 * A client that reads no further than what was sent has its answer. A client that reads
 * on, for the rest of what was declared, does not return while the connection is held.
 *
 * This is how the tests look at how much of an error answer a call reads. Classifying a
 * long body says nothing about that: a call can read all of it and then reject it.
 */
internal class HoldingServer(status: Int, declared: Long, sent: ByteArray) : AutoCloseable {
    private val listener = ServerSocket(0, 1, InetAddress.getLoopbackAddress())
    private val released = CountDownLatch(1)

    /** Open until every byte this server is ever going to send has been written. */
    val hasSent = CountDownLatch(1)

    @Volatile
    private var connection: Socket? = null
    val url: String get() = "http://127.0.0.1:${listener.localPort}"

    init {
        Thread {
            try {
                val socket = listener.accept().also { connection = it }
                val input = socket.getInputStream()
                // The request: its head up to the blank line, then as many bytes as it declares.
                val head = StringBuilder()
                while (!head.endsWith("\r\n\r\n")) {
                    val b = input.read()
                    if (b < 0) return@Thread
                    head.append(b.toChar())
                }
                var left = Regex("(?im)^content-length:\\s*(\\d+)").find(head)?.groupValues?.get(1)?.toInt() ?: 0
                while (left > 0) {
                    val n = input.read(ByteArray(left))
                    if (n < 0) return@Thread
                    left -= n
                }
                socket.getOutputStream().apply {
                    write("HTTP/1.1 $status Held\r\nContent-Type: application/json\r\nContent-Length: $declared\r\n\r\n".toByteArray())
                    write(sent)
                    flush()
                }
                hasSent.countDown()
                released.await()
            } catch (_: IOException) {
                // closed under it: the test is over
            }
        }.apply { isDaemon = true }.start()
    }

    override fun close() {
        released.countDown()
        runCatching { connection?.close() }
        runCatching { listener.close() }
    }
}

/**
 * [call]'s failure against a server that answers [status], declares 1 MiB, sends [sent]
 * bytes and holds. A failed test if the call has not returned [seconds] after the server
 * wrote its last byte: the time is counted from then, so a slow start of the call or of the
 * server is not taken for a call that is waiting for more.
 */
internal fun failureWhileHeld(
    sent: Int,
    route: String,
    seconds: Long = 10,
    status: Int = 403,
    call: (ModelRigClient) -> Unit,
): Throwable {
    val worker = Executors.newSingleThreadExecutor()
    HoldingServer(status, declared = 1L shl 20, sent = ByteArray(sent) { 'x'.code.toByte() }).use { held ->
        try {
            val outcome = worker.submit<Throwable?> {
                try {
                    call(ModelRigClient(held.url, "device-token"))
                    null
                } catch (t: Throwable) {
                    t
                }
            }
            if (!held.hasSent.await(30, TimeUnit.SECONDS)) {
                throw AssertionError("$route: the server never got to send its answer")
            }
            return try {
                outcome.get(seconds, TimeUnit.SECONDS) ?: throw AssertionError("$route: expected a failure")
            } catch (_: TimeoutException) {
                throw AssertionError("$route: still reading the error answer after $sent bytes of it")
            }
        } finally {
            held.close()
            worker.shutdownNow()
        }
    }
}
