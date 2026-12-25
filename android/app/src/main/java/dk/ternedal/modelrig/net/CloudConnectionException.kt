package dk.ternedal.modelrig.net

import java.io.IOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.net.UnknownHostException

/**
 * A direct cloud turn lost its connection, or never got one. Still an [IOException], so
 * everything that asks for that is unchanged; the type says that the call went to the cloud,
 * which the plain exception does not. No text from the platform is carried: it can name hosts.
 */
class CloudConnectionException private constructor(
    /** False when no connection to the cloud was made at all. */
    val connected: Boolean,
    cause: IOException,
) : IOException("cloud connection failed", cause) {
    companion object {
        /**
         * [e] as a cloud failure. A stop the user asked for is no failure, and a timeout has
         * its own sentence that names no machine: both are returned as they are.
         */
        fun from(e: IOException, cancelled: Boolean): IOException = when {
            cancelled || e is SocketTimeoutException || e is CloudConnectionException -> e
            else -> CloudConnectionException(
                connected = !(e is UnknownHostException || e is ConnectException || e is NoRouteToHostException),
                cause = e,
            )
        }
    }
}
