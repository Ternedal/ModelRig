package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.ChatResult

/**
 * U1-S3c-4 rev. 3-4: one turn's answer as it arrives, owned by the turn and not by its bubble.
 *
 * The bubble is updated by tasks of their own on the UI thread, in no promised order: the turn's
 * end may run before the last of them, and one may still wait when the turn is over. So:
 * - [arrive] and [cite] collect what came, on the thread that reads the stream; what is shown,
 *   saved and judged empty at the end is [end]'s one snapshot, never the bubble's text;
 * - an update runs only through [whileOpen]. After [end] it does nothing: it cannot change the
 *   finished bubble, the source badge, or a later turn's bubble at the same place (P2.3a).
 */
internal class StreamedTurn {
    data class Answer(
        val text: String, val source: ChatResult.Source?, val ragSources: List<String>,
        /** U4-P4c: who answered. Only with the rig's own words: it says who *will* answer before it does. */
        val person: String? = null,
    )

    private val text = StringBuffer()
    @Volatile private var source: ChatResult.Source? = null
    @Volatile private var ragSources: List<String> = emptyList()
    @Volatile private var person: String? = null
    @Volatile private var open = true

    fun arrive(from: ChatResult.Source, delta: String) {
        source = from
        text.append(delta)
    }

    fun cite(sources: List<String>) { ragSources = sources }

    fun answeredBy(who: String) { person = who }

    private fun soFar(): Answer {
        val said = text.toString()
        return Answer(said, source, ragSources, person.takeIf { said.isNotEmpty() && source == ChatResult.Source.LOCAL })
    }

    /** Runs [update] with what has arrived, unless the turn is over. UI thread, as [end]. */
    fun whileOpen(update: (Answer) -> Unit) { if (open) update(soFar()) }

    /** Ends the turn's updates and gives the answer. May be called again; the answer is the same. */
    fun end(): Answer { open = false; return soFar() }
}
