package dk.ternedal.modelrig.desktop

import kotlin.test.Test
import kotlin.test.assertEquals

class FriendlyModelNameTest {
    @Test
    fun showsFamilyAndSizeAndNeverGuesses() {
        assertEquals("Qwen3 30B", friendlyModelName("qwen3-30b-a3b-instruct-2507-q4_K_M"))
        assertEquals("Hermes3 8B", friendlyModelName("hermes3:8b"))
        assertEquals("Gpt-oss 120B", friendlyModelName("gpt-oss:120b-cloud"))
        assertEquals("Llama3.2 3B", friendlyModelName("llama3.2:3b"))
        assertEquals("Qwen2.5 14B", friendlyModelName("library/qwen2.5:14b"))
        // No size to read: short names are shown as given, long ones by their family only.
        assertEquals("mistral", friendlyModelName("mistral"))
        assertEquals("Ingen model valgt", friendlyModelName("Ingen model valgt"))
        assertEquals("Custom", friendlyModelName("custom-model-with-a-very-long-name-and-no-size"))
        assertEquals("", friendlyModelName(""))
    }
}
