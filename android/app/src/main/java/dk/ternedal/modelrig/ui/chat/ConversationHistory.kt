package dk.ternedal.modelrig.ui.chat

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.logic.ConversationSearch
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay

/**
 * The conversation list and the search in it, for the history screen (U5-V6c). Used on the UI thread.
 *
 * A search result belongs to one generation: the words, and the history as it was. New words and a
 * new list each begin a new generation, and what the messages gave for the old one is gone at that
 * moment, not when the next search is done. The list can only be replaced through [show], so no
 * change to it can leave an old result behind. Titles are matched all the time.
 */
class ConversationHistory(initial: List<ChatDb.ConvMeta>, private val settleMs: Long = 200) {
    private sealed interface Messages {
        /** Not read yet for this generation. */
        data object Reading : Messages
        data class Read(val lines: Map<Long, String>) : Messages
        data object Failed : Messages
    }

    var convos by mutableStateOf(initial)
        private set
    var typed by mutableStateOf("")
        private set

    /** Counts the lists shown: messages can change while the list itself is equal. */
    var revision by mutableIntStateOf(0)
        private set
    var generation by mutableIntStateOf(0)
        private set
    private var messages by mutableStateOf<Messages>(Messages.Reading)

    private val words get() = ConversationSearch.words(typed)

    fun show(list: List<ChatDb.ConvMeta>) {
        convos = list
        revision++
        begin()
    }

    /** The messages may have changed, the list not. */
    fun messagesChanged() = begin()

    fun type(text: String) {
        val before = words
        typed = text
        if (words != before) begin()
    }

    private fun begin() {
        generation++
        messages = Messages.Reading
    }

    /** Reads the messages for the current generation; run again for each new one. */
    suspend fun search(read: suspend (String) -> Map<Long, String>) {
        val mine = generation
        val asked = words
        if (asked.isEmpty()) return
        delay(settleMs)
        val got = try {
            Messages.Read(read(asked))
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            Messages.Failed
        }
        if (mine == generation) messages = got
    }

    /** The line that matched in this conversation's messages. */
    fun match(id: Long): String? = if (words.isEmpty()) null else (messages as? Messages.Read)?.lines?.get(id)

    fun visible(): List<ChatDb.ConvMeta> {
        val w = words
        return if (w.isEmpty()) convos else convos.filter { it.title.contains(w, ignoreCase = true) || match(it.id) != null }
    }

    /** Above the list when the messages could not be read. */
    val notice: String? get() = if (words.isNotEmpty() && messages == Messages.Failed) FAILED else null

    /** In place of the list when [visible] is empty. */
    val emptyText: String get() = when {
        convos.isEmpty() -> "Ingen samtaler endnu"
        messages is Messages.Read -> "Ingen match på \"$typed\""
        messages == Messages.Failed -> "Ingen titel matcher \"$typed\""
        else -> SEARCHING
    }

    companion object {
        const val SEARCHING = "Søger …"
        const val FAILED = "Beskederne kunne ikke gennemsøges. Kun titler vises."
    }
}
