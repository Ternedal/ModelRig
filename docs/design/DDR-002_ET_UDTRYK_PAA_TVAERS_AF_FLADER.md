# DDR-002 — Ét udtryk på tværs af Kalivs flader

**Status:** FORESLÅET 13/12-2026. Intet i dette dokument er besluttet. B1–B5 afgøres af Anders.
**Kilde:** Anders' opgave 13/12-2026 ("gennemgå alle brugerflader i Kaliv-universet og ensart dem") og en måling af default-branchen i de ni repositories samme dag.

DDR-001 gav Android-klienten én tokenkilde og en gate, der holder den. Denne DDR handler om de flader, DDR-001 ikke nåede: Windows-klienten, VR, webfladerne i søsterrepoerne, Cast-modtageren og kaliv.dk.

## Hvad der er målt

Målt på disse revisioner: ModelRig `d93ff5e0`, Kaliv `4c223080`, KalivHub-Receiver `49965e4f`, VoiceRig `6067684a`, BodyRig `597ed0be`, LanguageRig `bbf70d37`, VisionRig `1969682e`, KalivNexus `ac8a4d28`, KalivHub `d236ca1a`.

Metode: hver farveliteral i fladens kildefiler (hex, `rgb()`/`rgba()`, Compose `Color(0x…)`, Unity `Hex("#…")`) er talt og sammenlignet med farveværdierne i `assets/design/kaliv-ui-guide/kaliv-ui-tokens.json`. Alpha er ignoreret. "På token" betyder, at RGB-værdien findes i tokenfilen.

| Flade | Hvor | Farveliteraler | Forskellige | På token | Udtryk |
| --- | --- | --- | --- | --- | --- |
| Android | ModelRig `android/`, uden `ui/theme/` | 5 | 5 | 0 | Guld på varm sort. Alt andet går gennem `KalivTokens` |
| Windows | ModelRig `desktop/`, uden `KalivTokens.kt` | 136 | 39 | 60 (44 %) | Messing fra før redesignet (`#9A7136`, `#785A37`, `#8A6530`) |
| Kaliv VR | ModelRig `vr/Assets/Scripts` | 11 | 10 | 11 (100 %) | Guld på varm sort; værdierne er skrevet af i hånden |
| kaliv.dk | Kaliv `site.css` og `templates/` | 92 | 40 | 0 | Blå på marineblå og lys grå |
| Nest Hub | KalivHub-Receiver `index.html` | 41 | 35 | 0 | Blå; ankh tegnet som blåt neon |
| VoiceRig | VoiceRig `voicerig/ui/` | 82 | 71 | 0 | Blågrå, hvid primærknap |
| BodyRig | BodyRig `bodyrig/ui/` | 429 | 145 | 27 (6 %) | Teal i Person Studio; `index.html` er guld |
| LanguageRig | `evaluate.py` (sammenligningsrapport) | 4 | 4 | 0 | Blågrå |

VisionRig og KalivNexus har ingen brugerflade. KalivHub `main` indeholder kun README og LICENSE.

Det giver fem udtryk under ét navn: guld (Android, VR), messing (Windows), blå (kaliv.dk, Nest Hub), blågrå (VoiceRig, LanguageRig) og teal (BodyRig Person Studio).

### Mærket

Ankh-symbolet findes i to udgaver. Android og Windows bruger en ankh i bronze og guld: app-ikonerne, `kaliv_symbol_dark.png` og `kaliv_ankh_gold.png`. kaliv.dk bruger en blå krom-ankh som logo og app-ikon (`assets/kaliv-ankh-640.webp`, `kaliv-icon-512.png`), og hero-billedet er holdt i blåt. Modtageren tegner sin egen blå ankh i SVG.

### Skrift

Tokenfilen foreskriver EB Garamond til titler og Inter til resten.

- Android leverer begge familier (fem `.ttf` i `res/font/`).
- Windows-klienten leverer ingen skrifter. Titlerne bruger `FontFamily.Serif` tre steder, altså systemets serif.
- Kaliv VR bruger Unitys indbyggede `LegacyRuntime.ttf`.
- Webfladerne nævner Inter i deres font-stak uden at levere den. Ingen webflade bruger EB Garamond.

### Hvorfor fladerne er drevet fra hinanden

Tokenfilen når kun de to Kotlin-moduler. `scripts/design_tokens.py` skriver `KalivTokens.kt` til Android og Windows, og `tests/workflow_design_tokens.py` holder dem. Ingen anden flade arver noget.

- `kaliv-ui-tokens.css` var et håndholdt spejl, og ingen gate læste det. Af dets 34 roller med en modpart i JSON'en var 8 driftet, og 18 farvevariabler havde værdier, der ikke findes i JSON'en. Ingen flade brugte filen.
- BodyRig har skrevet Kalivs roller af i `bodyrig/ui/styles.css` og har en test, der holder dem. Person Studio indlæste derefter et stylesheet, der erklærede ti af rollerne om på `:root`. Testen læste den fil, der definerede rollerne, og forblev grøn.
- Windows-klienten har `KalivTokens.kt`, men 136 literaler ved siden af. DDR-001 konsekvens 2 udskød netop den migrering.
- kaliv.dk og modtageren er bygget uden reference til tokenfilen. Bannerne i `brand/05_handoff-docs/` siger: "Der er ingen blå i det gældende system." Planen for sitet (Kaliv issue #6, læst 13/12) omtaler blå som brandfarven.

## Forslag til beslutninger

### B1 — Én identitet

**Forslag:** Tokenfilen gælder for alle flader, der bærer navnet Kaliv, også kaliv.dk og Nest Hub. Blå udgår som brandfarve.

Det, der tipper valget: appen er produktet, DDR-001 er en beslutning, og brandpakken siger allerede guld. Sitet og modtageren er de to flader, hvor et nyt menneske møder Kaliv først, og de ligner et andet produkt.

Prisen: kaliv.dk kan ikke flyttes med CSS alene. Logo, ikoner og hero-billede (ti billedfiler i `assets/`) skal laves om. Det er billedarbejde, ikke kode.

**Alternativ B1b:** Produktfladerne følger tokenfilen; kaliv.dk beholder sit blå udtryk som en selvstændig markedsføringsflade. Billigere, men Kaliv har så to mærker, og modtageren skal stadig flyttes.

### B2 — Hvordan værdierne når de andre repositories

**Forslag:** JSON'en i ModelRig er eneste kilde. Generatoren skriver Kotlin og CSS (ModelRig #2571). Et søsterrepo skriver rolleværdierne af i toppen af sit stylesheet under de genererede navne og har en test, der holder dem og afviser farver uden for rollerne. Sådan gør BodyRig i dag og VoiceRig i #44.

Den ulempe, der accepteres: afskriften opdager ikke, at ModelRig ændrer en værdi. Kaliv-repoets ugentlige `release-drift`-workflow viser en måde at lukke det hul på, hvis værdierne begynder at flytte sig. De har ikke ændret sig siden 13/08-2026.

**Alternativ:** hvert repo henter den genererede CSS-fil ind som en kopi med en ugentlig driftkontrol. Mere mekanik, og i VoiceRig kræver en ny fil en ny rute, fordi UI'et serveres som en fast filliste.

### B3 — Roller, tokenfilen ikke har

BodyRig bruger en blå Signal-rolle til live tracking, inferens og runtime-aktivitet (`--signal`, `#48C7FF`). Den findes ikke i tokenfilen.

**Forslag:** Signal forbliver BodyRigs egen rolle, indtil en anden flade har brug for at vise det samme. Så flyttes den ind i JSON'en, og BodyRig læser den derfra.

### B4 — Skrift uden for Android

**Forslag:** Windows-klienten leverer EB Garamond og Inter, ligesom Android gør. Licenserne er allerede dokumenteret i `docs/design/FONT_LICENSES.md`. Webfladerne i søsterrepoerne bliver på systemskrift.

Det, der tipper valget: Windows-klienten er en af Kalivs tre klienter, og dens titler falder i dag tilbage på en systemserif. Værktøjsfladerne i VoiceRig og BodyRig har ingen titler i Garamond, og to skriftfiler i hvert repo er mere vægt end gevinst.

Åbent under B1: om kaliv.dk skal levere skrifterne.

### B5 — Statusfarver i værktøjsflader

Kalivs `ok`, `warn` og `danger` er afdæmpede med vilje. I en operatørflade skal en tilstand kunne ses med det samme. I #1421 og #44 er de holdt læsbare inden for rollerne: fuld styrke på kanten, og i VoiceRig en bjælke i venstre side.

**Forslag:** Lad det stå sådan, og se på det på riggen. Hvis det ikke er tydeligt nok, tilføjes stærkere statusroller i JSON'en. Fladerne finder ikke på deres egne.

En følge af guld som accent: rav kan ikke længere betyde "pas på" ved siden af accenten. I BodyRig har "kræver handling" derfor fået rollen `danger`, som den allerede har i HUD og Mission Control.

## Rækkefølge

| # | Flade | Arbejde | Status | Kan lande |
| --- | --- | --- | --- | --- |
| 1 | Tokenkilden | `kaliv-ui-tokens.css` genereres fra JSON'en og gates | ModelRig #2571, draft | Efter 2.0.21-manifestet (`scripts/` og `tests/` er i release-fingeraftrykket) |
| 2 | BodyRig Person Studio | Control room-laget erklærer ikke længere rollerne; 321 literaler flyttet til roller | BodyRig #1421, draft | Efter manifestet (`597ed0be` er pinnet) |
| 3 | VoiceRig | Stylesheet på 17 roller; guld primærknap | VoiceRig #44, draft | Efter manifestet (`6067684a` er pinnet) |
| 4 | Windows-klienten | 136 literaler i 7 filer fra messing til `gold.*`; derefter fjernes `brand.*` og `semantic.*` fra JSON'en, som DDR-001 foreskriver. Skrifter efter B4 | Ikke startet | Efter V1-tagget. Kotlin kan kun kompileres i CI, og resultatet skal ses på Windows |
| 5 | Android | De 5 literaler uden for `ui/theme/` til roller | Ikke startet | Efter V1-tagget |
| 6 | Kaliv VR | Konstanterne i `KalivVrPanel.cs` og `KalivVrPointer.cs` genereres eller gates | Ikke startet | Sammen med #2403 |
| 7 | Nest Hub | Blå til guld i `index.html`; ankh | Ikke startet | Afventer B1. Tre åbne draft-PR'er ændrer samme fil (KalivHub-Receiver #1, #4, #8); det bør lægges oven på den, der bliver hovedlinjen |
| 8 | kaliv.dk | Palette, logo, ikoner og hero-billede | Ikke startet | Afventer B1 og nye billeder |
| 9 | LanguageRig | Fire farver i rapporten til roller | Ikke startet | Når som helst |

Punkt 1–3 er uafhængige af B1: de gælder under både B1 og B1b.

## Hvad denne DDR ikke ændrer

- DDR-001 står. Tokenværdierne er uændrede.
- Ingen flade lægges om. Det er farveroller, primærknap og mærke, ikke layout.
- Radier, afstande og skriftstørrelser er ikke målt på tværs og er ikke en del af forslaget.

## Hvad målingen ikke dækker

- Billeder er set, ikke målt. Af sitets ti billedfiler er `kaliv-ankh-640.webp`, `kaliv-icon-512.png` og hero-billedet set.
- En literal kan være på token og alligevel bruges forkert, og omvendt. Tallet siger, hvor langt en flade er fra kilden, ikke om den ser rigtig ud.
- Intet er set på Windows, Pixel, Quest eller Nest Hub. Webfladerne er tegnet i headless Chrome på Linux.
- Åbne PR-grene i de ni repositories er ikke målt.

## Referencer

DDR-001 · `assets/design/kaliv-ui-guide/` · `brand/KALIV_BRAND_HANDOFF.md` · ModelRig #2571 · BodyRig #1421 · VoiceRig #44 · Kaliv issue #6 · dokumentationsgennemgangen 11/11 (#2371), hvis afgørelser ikke gentages her.
