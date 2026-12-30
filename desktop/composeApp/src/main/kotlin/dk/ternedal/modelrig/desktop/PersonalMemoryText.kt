package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.MemoryProblem
import dk.ternedal.modelrig.desktop.net.RememberedItem

/** U2-M1c-4: the app's own words for what Kaliv remembers, as on Android (#2722). Each says only what is known. */
internal object PersonalMemoryText {
    const val TITLE = "Hukommelse"
    const val INTRO = "Det, Kaliv husker. Det ligger på din rig, og programmet gemmer det ikke på denne pc. " +
        "Et svar, der bygger på noget herfra, bliver i samtalen. Det kan læses på alle enheder med adgang til samtaler, " +
        "også dem uden adgang til hukommelsen, og også efter at det er glemt her."
    const val EMPTY = "Kaliv husker ikke noget endnu."
    const val MORE = "Hent flere"
    const val CORRECT = "Ret"
    const val FORGET = "Glem"
    const val SAVE = "Gem rettelsen"
    const val CANCEL = "Fortryd"
    const val KEEP = "Behold"
    const val FORGET_TITLE = "Skal Kaliv glemme det?"
    const val FORGET_BODY = "Mindet og dets tidligere udgaver slettes på riggen. " +
        "Samtaler og sikkerhedskopier, hvor det også står, ændres ikke. Det kan ikke fortrydes."
    const val CORRECT_NOTE = "Mindet bliver rettet på riggen. Den gamle tekst ligger der også, til du beder Kaliv glemme mindet."
    const val RELOAD = "Hent igen"
    const val CLOSE = "Luk"
    const val WAITING = "Venter på svar fra riggen. Vinduet kan lukkes bagefter."
    const val REBOUND = "Adressen eller parringen er ændret. Luk vinduet, og åbn det igen."
    const val MAYBE_CHANGED = "Din seneste ændring kan være gennemført på riggen."
    const val LOADING = "Henter …"
    const val STALE = "Listen herunder er fra før og kan være forældet."
    const val READ_AGAIN = "Listen er hentet igen."
    const val CORRECTED = "✓ Rettet."
    const val FORGOTTEN = "✓ Glemt."
    const val LOCKED = "Kan ikke ændres herfra."

    /** As long as the rig takes, in characters as it counts them. */
    const val MAX = 4000

    fun length(text: String): Int = text.trim().let { it.codePointCount(0, it.length) }

    fun canSave(original: String, draft: String): Boolean =
        draft.isNotBlank() && length(draft) <= MAX && draft.trim() != original

    /** Why the model does not use it now, or null when it can. */
    fun notUsed(item: RememberedItem, nowSeconds: Double): String? = when {
        item.expiresAt != null && item.expiresAt <= nowSeconds -> "Udløbet – bruges ikke"
        item.reviewStatus == "pending" -> "Kalivs eget forslag – bruges ikke"
        item.reviewStatus != "confirmed" -> "Bruges ikke"
        else -> null
    }

    /** What it is about, when the text itself is not the user's whole statement. */
    fun about(item: RememberedItem): String? =
        if (item.predicate == "verbatim_user_statement") null
        else listOf(item.subject, item.predicate).filter { it != "user" }.joinToString(" · ").replace('_', ' ')

    fun of(problem: MemoryProblem, changing: Boolean): String = when (problem) {
        MemoryProblem.OFF -> "Hukommelsen er ikke slået til for enheder på riggen."
        MemoryProblem.NO_GRANT -> "Denne pc har ikke adgang til hukommelsen. Adgangen gives på riggen."
        MemoryProblem.UNPAIRED -> "Riggen kender ikke denne pc. Par den i Indstillinger."
        MemoryProblem.UNAVAILABLE -> if (changing) "Riggen kunne ikke ændre mindet lige nu. Intet er ændret." else "Hukommelsen er ikke tilgængelig på riggen lige nu."
        MemoryProblem.UNREACHABLE -> if (changing) "Riggen kan ikke nås. Intet er ændret." else "Riggen kan ikke nås."
        MemoryProblem.GONE -> "Mindet fandtes ikke længere på riggen."
        MemoryProblem.CHANGED -> "Mindet er ændret, siden du så det, så din ændring blev ikke gemt."
        MemoryProblem.NOT_CHANGEABLE -> "Det minde kan ikke ændres herfra. Intet er ændret."
        MemoryProblem.UNKNOWN -> "Riggen svarede ikke tydeligt, så det er uvist, om mindet blev ændret."
        MemoryProblem.DONE_ACCESS_ENDED -> "Ændringen blev gemt, men denne pc har ikke længere adgang til hukommelsen."
    }
}
