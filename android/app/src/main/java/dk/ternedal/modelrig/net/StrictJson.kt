package dk.ternedal.modelrig.net

import android.util.JsonReader
import android.util.JsonToken
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.io.StringReader

/**
 * The whole of [body] as one JSON object, or an [IllegalStateException]. `JSONObject(String)` stops
 * after the first object and takes loose syntax, so a body with something after it, or that is not
 * JSON, would pass for an answer. A name given twice is refused too: it says two things.
 */
internal fun strictJsonObject(body: String): JSONObject = try {
    JsonReader(StringReader(body)).use { reader ->
        reader.isLenient = false
        val root = reader.value() as? JSONObject
        check(root != null && reader.peek() == JsonToken.END_DOCUMENT)
        root
    }
} catch (e: IOException) { // the reader's word for bad syntax; nothing was wrong with the connection
    throw IllegalStateException("not one JSON object")
}

/** [room]: levels left. The rig uses three; without a limit a body could use up the stack. */
private fun JsonReader.value(room: Int = 8): Any = if (room == 0) error("too deep") else when (peek()) {
    JsonToken.BEGIN_OBJECT -> JSONObject().also { o ->
        beginObject()
        while (hasNext()) {
            val name = nextName()
            check(!o.has(name))
            o.put(name, value(room - 1))
        }
        endObject()
    }
    JsonToken.BEGIN_ARRAY -> JSONArray().also { a ->
        beginArray()
        while (hasNext()) a.put(value(room - 1))
        endArray()
    }
    JsonToken.STRING -> nextString()
    JsonToken.NUMBER -> nextDouble()
    JsonToken.BOOLEAN -> nextBoolean()
    JsonToken.NULL -> { nextNull(); JSONObject.NULL }
    else -> error("not a value")
}
