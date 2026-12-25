package dk.ternedal.modelrig.desktop

/**
 * The rig answers 401 when it has no token or does not know it. Tokens do not expire (store.go
 * TouchByTokenHash), so the sentence does not say so (rig run 20/12, F4).
 */
internal const val UNAUTHORIZED_TEXT =
    "Ikke godkendt. Rig'en kender ikke denne enhed (ikke parret, tilbagekaldt eller parret på ny)."
