package dk.ternedal.modelrig.logic

/**
 * The start screen's line about where answers come from.
 *
 * It used to be the fixed text "Alt kører på din rig", also with Ollama Cloud selected.
 * "Alt" is a promise about privacy, so it is shown only when nothing the user has chosen
 * can send a turn to the cloud: neither the text route, nor voice, nor the opt-in fallback.
 *
 * The inputs are the ones the turn itself uses: `mode` and the key as in [TurnRouter],
 * voice as in the routing strip, the fallback as in [CloudFallbackPolicy] (opted in AND a key).
 */
object AnswerSource {
    const val LOCAL = "Alt kører på din rig"
    const val CLOUD = "Svarer fra Ollama Cloud"
    const val CLOUD_WITHOUT_KEY = "Ollama Cloud mangler en nøgle"
    const val CLOUD_VOICE = "Tekst fra din rig, tale fra Ollama Cloud"
    const val CLOUD_FALLBACK = "Din rig svarer, ellers Ollama Cloud"
    const val CLOUD_VOICE_AND_FALLBACK = "Din rig. Tale og reserve: Ollama Cloud"

    fun text(
        mode: String, // "rig" | "cloud"
        hasCloudKey: Boolean,
        voiceUsesCloud: Boolean,
        autoCloudFallback: Boolean,
    ): String {
        // Without a key a cloud turn is refused before anything is sent, so nobody answers.
        if (mode == "cloud") return if (hasCloudKey) CLOUD else CLOUD_WITHOUT_KEY
        val voice = hasCloudKey && voiceUsesCloud
        val fallback = hasCloudKey && autoCloudFallback
        return when {
            voice && fallback -> CLOUD_VOICE_AND_FALLBACK
            voice -> CLOUD_VOICE
            fallback -> CLOUD_FALLBACK
            else -> LOCAL
        }
    }
}
