# Kaliv UI Design Guide

Denne pakke omsætter det godkendte Kaliv UI-koncept til en konkret implementeringsguide.

## Start her
- `Kaliv_UI_Design_Guide.pdf` - læsevenlig, endelig designguide
- `Kaliv_UI_Target_Mockup.png` - visuelt mål for dark og light mode
- `Kaliv_UI_Annotated_Mockup.png` - nummereret layoutreference

## Udviklerfiler
- `kaliv-ui-tokens.json` — **den eneste tokenkilde.** Værdier ændres her og ingen andre steder.
- `kaliv-ui-tokens.css` — **genereret** fra JSON'en til webflader. Rediger den ikke i hånden.
- `KALIV_UI_IMPLEMENTATION_CHECKLIST.md`
- `../../thinking/GIF/kaliv_thinking_transparent_128.gif` (thinking-animationen, se `assets/thinking/`)

Guiden dækker farver, typografi, layout, komponenter, chatadfærd, states, motion, responsivitet, accessibility og definition of done.

## Tokens: én kilde, genererede kopier

`scripts/design_tokens.py` skriver tre filer fra `kaliv-ui-tokens.json`:

| Fil | Bruges af |
| --- | --- |
| `android/app/src/main/java/dk/ternedal/modelrig/ui/theme/KalivTokens.kt` | Android-klienten |
| `desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/KalivTokens.kt` | Windows-klienten |
| `assets/design/kaliv-ui-guide/kaliv-ui-tokens.css` | webflader |

```
python3 scripts/design_tokens.py           # skriv filerne
python3 scripts/design_tokens.py --check   # exit 1 ved drift
```

`tests/workflow_design_tokens.py` kører `--check` i CI og kontrollerer desuden, at
CSS-filen siger det samme som JSON'en, rolle for rolle.

Ét sted står noget i CSS-filen, som ikke kommer fra JSON'en: de skrifter, en side
falder tilbage på, når Inter eller EB Garamond ikke er installeret. Stakken er
godkendt i `FONT_STACK` i `tests/workflow_design_tokens.py`, og generatoren har sin
egen kopi i `CSS_FONT_FALLBACK`. Den ændres begge steder eller ingen af dem; testen
bliver rød, hvis de to er uenige.

En rolle hedder det samme på alle platforme: `color.dark.surfaceDim` i JSON'en er
`KalivTokens.Dark.surfaceDim` i Kotlin og `--kaliv-dark-surface-dim` i CSS. Et
stylesheet bør bruge de tematiserede navne (`--kaliv-canvas`, `--kaliv-text`,
`--kaliv-accent` osv.): de følger mørkt tema, medmindre dokumentet sætter
`data-theme="light"`.

## Gældende designbeslutninger

- [`docs/design/DDR-001_KALIV_REDESIGN_FASE0.md`](../../../docs/design/DDR-001_KALIV_REDESIGN_FASE0.md)
  — palette, kontrast, px→dp-skala og scope for redesignet (august 2026).
- [`redesign-2026-08/`](redesign-2026-08/README.md) — handoff-pakken, som
  tokenskema 2.0 bygger på. `Kaliv_UI_Design_Guide.pdf` og de to mockups i denne
  mappe er fra før redesignet; hvor de og tokenfilen er uenige om en værdi, gælder
  tokenfilen.
