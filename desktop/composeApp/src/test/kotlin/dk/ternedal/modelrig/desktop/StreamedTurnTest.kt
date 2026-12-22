package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.ChatResult.Source
import kotlin.test.Test
import kotlin.test.assertEquals

/** #2668 rev. 4 (P2.3a): an update launched by one turn changes nothing once that turn is over. */
class StreamedTurnTest {
    /** The window's state, and the updates that wait to run, in the order the test picks. */
    private class Window {
        val bubbles = mutableListOf<String>()
        var badge: Source? = null
        val waiting = ArrayDeque<() -> Unit>()
        fun show(index: Int): (StreamedTurn.Answer) -> Unit = { said ->
            said.source?.let { badge = it }
            bubbles[index] = said.text + said.ragSources.joinToString("") { " [$it]" }
        }
    }

    private fun StreamedTurn.say(w: Window, from: Source, delta: String) {
        arrive(from, delta)
        w.waiting += { whileOpen(w.show(0)) }
    }

    @Test
    fun anOldTurnsUpdateNeverTouchesTheNextTurnAtTheSamePlace() {
        val w = Window()
        val old = StreamedTurn()
        w.bubbles += ""
        old.say(w, Source.CLOUD, "Gam")
        old.say(w, Source.CLOUD, "melt")
        assertEquals(StreamedTurn.Answer("Gammelt", Source.CLOUD, emptyList()), old.end())
        // A retry puts its own bubble at the same place while the old updates still wait.
        val late = w.waiting.toList().also { w.waiting.clear() }
        w.bubbles[0] = ""; w.badge = null
        val new = StreamedTurn()
        new.say(w, Source.LOCAL, "Nyt")
        late.forEach { it() }
        assertEquals("" to null, w.bubbles[0] to w.badge, "neither the bubble nor the badge")
        w.waiting.removeFirst()()
        assertEquals("Nyt" to Source.LOCAL, w.bubbles[0] to w.badge)
        late.forEach { it() }
        assertEquals("Nyt" to Source.LOCAL, w.bubbles[0] to w.badge)
        assertEquals("Nyt", new.end().text)
    }

    @Test
    fun theAnswerIsWholeInAnyOrder() {
        val w = Window()
        val turn = StreamedTurn()
        w.bubbles += ""
        turn.cite(listOf("a.pdf"))
        w.waiting += { turn.whileOpen(w.show(0)) }
        turn.say(w, Source.LOCAL, "Hej ")
        turn.say(w, Source.LOCAL, "der.")
        w.waiting.reversed().forEach { it() }
        assertEquals("Hej der. [a.pdf]", w.bubbles[0], "whole, once")
        val end = turn.end()
        assertEquals(StreamedTurn.Answer("Hej der.", Source.LOCAL, listOf("a.pdf")), end)
        assertEquals(end, turn.end())
        assertEquals("", StreamedTurn().end().text)
    }
}
