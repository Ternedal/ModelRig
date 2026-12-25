package dk.ternedal.modelrig.ui.chat

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.logic.ConversationSearch
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow

/**
 * The conversation list and the search in it, for the history screen (U5-V6c). Used on the UI thread.
 *
 * [changes] counts the writes to the history ([ChatDb.historyChanges]). [watch] follows it on its
 * own, apart from the reading of the list: a change drops the search result also while the list
 * cannot be read. What [refresh] and [search] have read is used only if the count still is what it
 * was before the reading, and the list was not changed here meanwhile ([remove], [rename]). While a
 * refresh is under way, or could not read, the list is not [current]: it is shown, and its titles
 * match, but nothing is said to be missing from it.
 *
 * A search result belongs to one generation: the words, and the history as it was. New words and any
 * change to the history begin a new one, and the old result is gone at that moment.
 */
class ConversationHistory(
    initial: List<ChatDb.ConvMeta>?,
    private val changes: StateFlow<Long>,
    /** The count from before [initial] was read. */
    since: Long,
    private val settleMs: Long = 200,
    private val retryMs: Long = 2_000,
) {
    private sealed interface Messages {
        /** Not read yet for this generation. */
        data object Reading : Messages
        data class Read(val lines: Map<Long, String>) : Messages
        data object Failed : Messages
    }

    var convos by mutableStateOf(initial.orEmpty())
        private set
    var typed by mutableStateOf("")
        private set

    /** False from the moment the history is known to have changed until the list is read again. */
    var current by mutableStateOf(initial != null)
        private set
    private var listFailed by mutableStateOf(initial == null)

    /** Counts the lists shown: messages can change while the list itself is equal. */
    var revision by mutableIntStateOf(0)
        private set
    var generation by mutableIntStateOf(0)
        private set
    private var messages by mutableStateOf<Messages>(Messages.Reading)

    /** The count this history has taken in. */
    var seen by mutableLongStateOf(since)
        private set

    private val words get() = ConversationSearch.words(typed)

    /** Follows the writes for as long as the screen is there; never waits for a reading. */
    suspend fun watch() {
        changes.collect { n ->
            if (n != seen) {
                seen = n
                current = false
                begin()
            }
        }
    }

    /** Reads the list until it has one that nothing has overtaken. Run again for each new [seen]. */
    suspend fun refresh(read: suspend () -> List<ChatDb.ConvMeta>) {
        current = false
        begin()
        while (true) {
            val mine = revision
            val at = changes.value
            val list = try {
                read()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                null
            }
            if (mine != revision || at != changes.value) continue
            if (list != null) {
                replace(list)
                seen = at
                current = true
                listFailed = false
                return
            }
            listFailed = true
            delay(retryMs)
        }
    }

    /** Deleted here: gone from the list at once. */
    fun remove(id: Long) = replace(convos.filterNot { it.id == id })

    fun rename(id: Long, title: String) = replace(convos.map { if (it.id == id) it.copy(title = title) else it })

    private fun replace(list: List<ChatDb.ConvMeta>) {
        convos = list
        revision++
        begin()
    }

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
        val at = changes.value
        val got = try {
            Messages.Read(read(asked))
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            Messages.Failed
        }
        // A write meanwhile: [watch] begins a new generation for it, and this result is not used.
        if (mine == generation && at == changes.value) messages = got
    }

    /** The line that matched in this conversation's messages. */
    fun match(id: Long): String? = if (words.isEmpty()) null else (messages as? Messages.Read)?.lines?.get(id)

    fun visible(): List<ChatDb.ConvMeta> {
        val w = words
        return if (w.isEmpty()) convos else convos.filter { ConversationSearch.inTitle(it.title, w) || match(it.id) != null }
    }

    /** Above the list when what is shown may be incomplete. */
    val notice: String? get() = when {
        listFailed -> LIST_FAILED
        words.isNotEmpty() && messages == Messages.Failed -> FAILED
        else -> null
    }

    /** In place of the list when [visible] is empty. Says that something is missing only when all is read. */
    val emptyText: String get() = when {
        listFailed -> LIST_UNKNOWN
        words.isEmpty() -> if (current) "Ingen samtaler endnu" else READING
        messages == Messages.Failed && current -> "Ingen titel matcher \"$typed\""
        messages is Messages.Read && current -> if (convos.isEmpty()) "Ingen samtaler endnu" else "Ingen match på \"$typed\""
        else -> SEARCHING
    }

    companion object {
        const val SEARCHING = "Søger …"
        const val READING = "Henter samtaler …"
        const val FAILED = "Beskederne kunne ikke gennemsøges. Kun titler vises."
        const val LIST_FAILED = "Samtalelisten kunne ikke opdateres. Prøver igen …"
        const val LIST_UNKNOWN = "Samtalerne kan ikke vises lige nu."
        const val RENAME_FAILED = "Samtalen kunne ikke omdøbes. Prøv igen."
    }
}
