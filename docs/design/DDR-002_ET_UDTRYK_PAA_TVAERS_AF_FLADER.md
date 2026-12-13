# DDR-002 — Ét udtryk på tværs af Kalivs flader

**Status:** FORESLÅET 13/12-2026, revision 4 samme dag. Intet i dette dokument er besluttet. B1–B5 afgøres af Anders.
**Kilde:** Anders' opgave 13/12-2026 ("gennemgå alle brugerflader i Kaliv-universet og ensart dem"), en måling af default-branchen i de ni repositories, og ChatGPT's reviews 6319063272 (revision 1), 6319193116 (revision 2) og 6320238051 (revision 3).

DDR-001 gav Android-klienten én tokenkilde og en gate, der holder den. Denne DDR handler om de flader, DDR-001 ikke nåede: Windows-klienten, VR, webfladerne i søsterrepoerne, Cast-modtageren og kaliv.dk.

## Hvad ordene betyder her

| Ord | Betyder |
| --- | --- |
| **På main** | Ligger på default-branchen på den SHA, der står nedenfor |
| **På gren** | Ligger på en draft-PR. Ikke reviewet til ACCEPT, ikke merget |
| **Holdt af test** | En test på grenen bliver rød, hvis det brydes, og det er prøvet ved at bryde det |
| **Set** | Tegnet i headless Chrome på Linux og sammenlignet før/efter med øjne, af Claude |
| **Ikke set** | Hverken på Windows, Pixel, Quest, Nest Hub eller riggen, og ikke af Anders |
| **Foreslået** | Står kun i dette dokument |

## Hvad der er målt

Revisioner (default-branch 13/12):

| Repository | SHA |
| --- | --- |
| ModelRig | `d93ff5e08ad4204b2dfce52d1c2cfc836feb9621` |
| Kaliv | `4c22308012052622a5b0b985b49fe61b2fa5d667` |
| KalivHub-Receiver | `49965e4f1f6a03050ed9abd471fd1b5a645b87af` |
| VoiceRig | `6067684a0b47ac18ea110cee7d016017b7267f3d` |
| BodyRig | `597ed0be6a1b88ecacb5c3708bf536d6847d2a11` |
| LanguageRig | `bbf70d375c83b05d58b763063fc230e6fa6f1ad4` |
| VisionRig | `1969682ec8bc51089c1c595fe923022ec688da5e` |
| KalivNexus | `ac8a4d28fffbcb8fcaaacc96741ca0cf6b62876d` |
| KalivHub | `d236ca1a6e0b068ae49f19b580fb3b3d7657528c` |

Metode: hver farveliteral i fladens kildefiler er talt og sammenlignet med farveværdierne i `assets/design/kaliv-ui-guide/kaliv-ui-tokens.json`. Alpha er ignoreret. "På token" betyder, at RGB-værdien findes i tokenfilen. Scriptet står i bilag A; kørt mod de seks checkouts giver det tabellen nedenfor, tal for tal.

| Flade | Filer, der er talt | Antal filer | Literaler | Forskellige | På token | Udtryk |
| --- | --- | --- | --- | --- | --- | --- |
| Android | ModelRig `android/app/src/main/java/**/*.kt` uden `ui/theme/` | 155 | 5 | 5 | 0 | Guld på varm sort. Alt andet går gennem `KalivTokens` |
| Windows | ModelRig `desktop/composeApp/src/main/kotlin/**/*.kt` uden `KalivTokens.kt` | 96 | 136 | 39 | 60 (44 %) | Messing fra før redesignet (`#9A7136`, `#785A37`, `#8A6530`) |
| Kaliv VR | ModelRig `vr/Assets/Scripts/*.cs` | 5 | 11 | 10 | 11 (100 %) | Guld på varm sort; værdierne er skrevet af i hånden |
| kaliv.dk | Kaliv `site.css`, `templates/**/*.html` | 16 | 92 | 40 | 0 | Blå på marineblå og lys grå |
| Nest Hub | KalivHub-Receiver `index.html` | 1 | 41 | 35 | 0 | Blå; ankh tegnet som blåt neon |
| VoiceRig | VoiceRig `voicerig/ui/*.{css,html,js}` | 6 | 82 | 71 | 0 | Blågrå, hvid primærknap |
| BodyRig | BodyRig `bodyrig/ui/*.{css,html,js}` | 68 | 429 | 145 | 27 (6 %) | Teal i Person Studio; `index.html` er guld |
| LanguageRig | LanguageRig `src/languagerig/evaluate.py` (sammenligningsrapporten) | 1 | 4 | 4 | 0 | Blågrå |

Compose-literaler er `Color(0x…)`; alt andet er hex og `rgb()`/`rgba()`. Farvenavne og andre notationer tælles ikke af scriptet. VisionRig og KalivNexus har ingen brugerflade. KalivHub `main` indeholder kun README og LICENSE.

Det giver fem udtryk på default-branchen under ét navn: guld (Android, VR), messing (Windows), blå (kaliv.dk, Nest Hub), blågrå (VoiceRig, LanguageRig) og teal (BodyRig Person Studio).

### Åbne PR'er ændrer billedet

Revision 1 målte kun default-branchen og sagde det. Det var ikke nok til at bære en anbefaling: en gennemgang af åbne PR'er i ModelRig, BodyRig, VoiceRig, KalivHub-Receiver og KalivHub fandt dette.

- **ModelRig #2403** (Kaliv VR, åben, head `27667b788036c34a433d6a317683b2e8d6b1493e`) flytter VR-klienten fra guld til blå. `KalivVrPanel.cs` får marineblå bund (`#061326`, `#0A2038`), guld som accent (`#F4B544`) og blå som glød (`#20B9FF`, `#65E5FF`). Målt som ovenfor: 23 filer, 20 literaler, 0 på token.
- Samme PR tilføjer `vr/Design/` med "Kaliv VR — Designpakke v2.1". Pakken godkender ét billede: en splash med en blå hologramfigur. Dens README giver status som "Godkendt **visuelt splash-koncept** v2.1; ikke en fuldt lagopdelt produktionspakke" og skriver: "Designfarverne er konceptbaserede; verificer mod kaliv.dk's faktiske brandfarver inden produktionsrelease."
- Pakken har sin egen tokenfil, `vr/Design/docs/design-tokens.json` og `.css`. JSON'en kalder sig selv "visual reference / derived assets". Det er alligevel en anden tokenkilde i det repo, hvor DDR-001 siger, at der er én. CSS-filen bruger navnene `--kaliv-surface`, `--kaliv-text` og `--kaliv-muted`, som #2571 også genererer, med andre værdier.
- **KalivHub-Receiver #1, #4 og #8** (alle draft) ændrer `index.html`. #1 beholder modtagerens egne blå variabler.

Det viser, hvad der er på vej ind, ikke hvad der er besluttet. Et godkendt splash-koncept er et billede; det er ikke en beslutning om palette, tokens eller identitet. Revision 2 skrev her, at "det nyeste godkendte designmateriale er blåt", og byggede B1 på det. Det gav et billede autoritet som farvepolitik, og det er trukket tilbage (review 6319193116).

### Mærket

Ankh-symbolet findes i to udgaver. Android og Windows bruger en ankh i bronze og guld: app-ikonerne, `kaliv_symbol_dark.png` og `kaliv_ankh_gold.png`. kaliv.dk bruger en blå krom-ankh som logo og app-ikon (`assets/kaliv-ankh-640.webp`, `kaliv-icon-512.png`), og hero-billedet er holdt i blåt. Modtageren tegner sin egen blå ankh i SVG. VR-pakken i #2403 har en tredje, vektoriseret ankh.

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
- kaliv.dk, modtageren og VR-pakken er bygget uden reference til tokenfilen. Bannerne i `brand/05_handoff-docs/` siger: "Der er ingen blå i det gældende system." Planen for sitet (Kaliv issue #6, læst 13/12) omtaler blå som brandfarven.

## Forslag til beslutninger

### B1 — Hvilken identitet

Hvad der har autoritet i dag:

| Kilde | Hvad den er | Hvad den siger om farve |
| --- | --- | --- |
| DDR-001 (august, på main) | Anders' beslutning | Guld på varm sort. Brandpakkens bannere: "Der er ingen blå i det gældende system." |
| kaliv.dk og Nest Hub-modtageren (på main i deres repositories) | Flader bygget i blåt | Ingen beslutning om farveidentitet er fundet bag dem. Kaliv issue #6 omtaler blå som brandfarven |
| VR-pakken v2.1 (på gren, #2403) | Et godkendt visuelt splash-koncept | Ét billede med en blå hologramfigur. Pakken siger selv, at farverne er konceptbaserede |
| BodyRigs Ember og Signal (på main, holdt af test) | En rollefordeling i ét repository | Guld er identitet, blå er det, der er live |

Den eneste beslutning om Kalivs farveidentitet, der er fundet i det gennemgåede materiale, er altså guld. Blå findes på to flader på main, på VR-panelet i en åben PR og i ét godkendt billede, men intet af det, der er gennemgået, beslutter blå som identitet. Gennemgået er default-branchen i de ni repositories, de åbne PR'er i fem af dem og Kaliv issue #6. At en beslutning ikke er fundet dér, er ikke det samme som, at den ikke findes.

Valget har to led. Første led: er identiteten guld eller blå? Andet led, kun hvis guld: må andre flader end BodyRig bruge blå til at vise, at noget kører?

| | Hvad det betyder | Hvad det koster |
| --- | --- | --- |
| **1. Guld, og blå kun i BodyRig** | Tokenfilen som den er gælder alle flader. Blå findes ét sted: BodyRigs Signal, som en navngiven undtagelse (B3). Ingen anden flade bruger blå, heller ikke til at vise "live" | Sitets logo, ikoner og hero-billede (ti billedfiler) laves om. Modtageren flyttes. VR-panelets blå glød og bund i #2403 fjernes. En flade, der vil vise "live", gør det med de roller, tokenfilen har, eller uden farve. Det godkendte splash-billede står uden for systemet: det får en skrevet undtagelse eller tegnes om |
| **2. Blå** | Tokenfilens værdier skiftes til sitets. DDR-001 afløses | Android-redesignet (Roborazzi-baselines) og Windows-klienten flyttes. #1421 og #44 skal omtones. App-ikonerne laves om |
| **3. Guld, og blå som fælles rolle** | Guld er identitet, mærke og primær handling. Blå er det levende: live-tilstand, inferens, stream, kroppen som hologram. Begge står i JSON'en, og alle flader bruger samme blå | Det samme som 1 for sitets identitet, modtagerens identitet og VR-panelets bund. VR-panelet og modtageren beholder blå som live-farve, med tokenfilens værdi. Dertil en ny tokenfamilie og en regel, der skal holdes på alle flader |

De tre muligheder som politik:

| | Mulighed 1 | Mulighed 2 | Mulighed 3 |
| --- | --- | --- | --- |
| Identitet, navn og primær handling | Guld | Blå | Guld |
| Ankh-mærket | Guld | Blå | Guld |
| Blå til "det kører nu" | Kun BodyRig, som navngiven undtagelse. Ingen andre flader | Blå er accenten; en farve til "kører" skal findes | Fælles rolle på alle flader |
| Tokenkilden | Som den er | Værdierne skiftes | Udvides med Signal |
| Hvad der flyttes | Sitet, modtageren og VR-panelet til guld og varm sort; blå fjernes fra VR-panelet og modtageren | Android, Windows, BodyRig og VoiceRig til blå | Som 1 for bund og identitet; VR-panelet, modtageren og BodyRig får samme blå fra tokenfilen |
| Hvad der skal holdes bagefter | Én undtagelse i BodyRigs test, ved siden af tokenfilen | Én palet | Én palet og én regel: blå aldrig til identitet, guld aldrig til "kører" |

**Forslag: 3.** Begrundelsen er funktion, ikke autoritet:

- Identitet og "det kører nu" er to forskellige ting at vise. Har de hver sin farve, kan en operatør se forskel på "tryk her" og "den arbejder".
- Fordelingen er prøvet ét sted. BodyRig har den på main, og en test holder den.
- I dag findes blå i tre udgaver uden fælles kilde: BodyRigs `#48C7FF`, VR-panelets `#20B9FF` og `#65E5FF` i #2403, og modtagerens egne. Mulighed 1 fjerner to af dem og lader BodyRigs stå alene som undtagelse. Mulighed 3 gør de tre til én rolle med én værdi.
- Det godkendte splash-koncept kan blive, som det er. Det er en følge af forslaget, ikke en grund til det.

Reglen, mulighed 3 kræver:

- Blå bruges aldrig til mærke, navn, primærknap, valgt eller fokus, og aldrig som bund.
- Guld bruges aldrig til at vise, at noget kører.
- Bunden er tokenfilens varme sort på alle flader. VR-panelets marineblå bund og sitets blå bund flyttes.
- **Ankh-mærket er identitet og er guld:** app-ikon, logo, header og favicon. En blå ankh må kun forekomme inde i et billede af hologrammet, som i VR-splashen, aldrig som logo eller ikon. Sitets blå krom-ankh og modtagerens blå SVG-ankh udskiftes med mærket i guld.

Under mulighed 1 er mærket guld på samme måde. Under mulighed 2 er det blåt.

Forskellen på 1 og 3 er ét spørgsmål: må andre flader end BodyRig vise "det kører nu" med blå? Identitet, primær handling og mærke er guld i begge, og sitet og modtageren skal flyttes i begge. Under 1 er svaret nej: VR-panelet og modtageren mister deres blå, og BodyRigs Signal bliver stående som den ene undtagelse, der skal passes ved siden af tokenfilen. Under 3 er svaret ja: blå får et navn og en værdi i tokenfilen, og de tre flader bruger den samme. Den mindst mulige beslutning er 1.

Revisionerne har ikke sagt det samme, og det skal stå her. Revision 1 foreslog 1, fordi brandpakken siger guld; det er sandt. Revision 2 foreslog 3, fordi "det senest godkendte materiale er blåt"; det var forkert læst. Revision 3 foreslog 3 af de fire grunde ovenfor, men beskrev mulighed 1 som to forskellige politikker på én gang: blå kun i BodyRig, og hver flade med sin egen blå (review 6320238051). Revision 4 gør mulighed 1 til én politik. Ingen af revisionerne er en beslutning.

Om blå er den retning, Anders har valgt siden august, kan kun Anders sige. Intet af det, der er gennemgået, siger det. Er svaret ja, er det mulighed 2.

### B2 — Hvordan værdierne når de andre repositories

**Forslag, to trin:**

1. Nu: JSON'en i ModelRig er eneste kilde, og generatoren skriver Kotlin og CSS (#2571, på gren). Et søsterrepo skriver rolleværdierne af i toppen af sit stylesheet under de genererede navne og har en kontrakttest. Sådan er #1421 og #44 bygget.
2. Når #2571 er på main: søsterrepoerne henter den genererede CSS-fil ind uændret sammen med kildens commit og filens SHA-256, og testen holder kopien mod dem.

ChatGPT's review anbefaler trin 2 som målet ("versionsbundet afledning fra kilden") og advarer mod tre hjemmelavede testsystemer for samme kontrakt. Trin 1 findes, fordi en kopi ikke kan bindes til en SHA på main, før filen er der. Den ulempe, der foreslås accepteret i mellemtiden: afskriften opdager ikke, at ModelRig ændrer en værdi. Værdierne har ikke ændret sig siden 13/08-2026.

For ikke at få tre systemer bruger BodyRig og VoiceRig den samme CSS-læser, ord for ord. I VoiceRig kræver trin 2 en ny rute, fordi UI'et serveres som en fast filliste.

### B3 — Roller, tokenfilen ikke har

BodyRig bruger en blå Signal-rolle til live tracking, inferens og runtime-aktivitet (`--signal`, `#48C7FF`). Den findes ikke i tokenfilen.

**Forslag:** følger B1. Under mulighed 3 flyttes Signal ind i JSON'en som Kalivs anden rolle, og BodyRig, VR og modtageren læser den derfra. Under mulighed 1 forbliver den BodyRigs egen, som en navngiven undtagelse, og ingen anden flade bruger blå; BodyRigs test tillader i dag de fire Signal-værdier og ingen andre blå. Under mulighed 2 bliver den accenten.

### B4 — Skrift uden for Android

**Forslag:** Windows-klienten leverer EB Garamond og Inter, ligesom Android gør. Licenserne er allerede dokumenteret i `docs/design/FONT_LICENSES.md`. Webfladerne i søsterrepoerne bliver på systemskrift.

Det, der tipper valget: Windows-klienten er en af Kalivs tre klienter, og dens titler falder i dag tilbage på en systemserif. Værktøjsfladerne i VoiceRig og BodyRig har ingen titler i Garamond, og to skriftfiler i hvert repo er mere vægt end gevinst.

Åbent under B1: om kaliv.dk skal levere skrifterne.

### B5 — Statusfarver i værktøjsflader

Kalivs `ok`, `warn` og `danger` er afdæmpede med vilje. I en operatørflade skal en tilstand kunne ses med det samme.

Hvad der er gjort på grenene, og hvor langt det er prøvet:

| | På gren | Holdt af test | Set | Ikke set |
| --- | --- | --- | --- | --- |
| VoiceRig: `good`/`warn`/`bad` har hver sin rolle på kant og bjælke; teksten har én farve | #44 | Ja | Alle tre med statisk markup. `warn` desuden fra en kørende service: startet lokalt på Linux uden `[voice]` og uden ModelRig, hvor servicen selv melder to `warn` på System-fanen | `good` og `bad` fra en kørende service. Windows |
| BodyRig: aktiv er guld, godkendt er `ok`, forældet er `warn`, "kræver handling" er `danger` | #1421 | Rollerne ja. At tilstande kan skelnes: for HUD-signalet og gemmetilstanden ja, ellers nej | Tilstandsklasserne sat i hånden på en side med de rigtige stylesheets. HUD-signalet og gemmetilstanden desuden på den rigtige side i en kørende service, med og uden `prefers-reduced-motion` | En rigtig person med fidelity-tilstande, gallerier og kørende jobs |

To par af tilstande for samme komponent havde mistet forskellen i tekstfarve på de første heads. Review 6319192866 fandt det ene (HUD-signalet: set drift og ny drift). En mekanisk gennemgang af alle par, pr. egenskab og med alpha, fandt det andet (personlighedsmatricen: "gemmer" og "gemt"). Begge er skilt igen og holdt af test. Ét par er tilbage med vilje: ny drift og et almindeligt aktivt signal har samme tekstfarve. De skilles ikke af farve alene: signalet siger "NY" og antallet i tekst, og ny drift har glød; dertil kommer kantens og prikkens farve. Testen holder teksten og farverne.

Fire svagheder, der er set og ikke løst:

- Teksten for "set drift", "gemmer" og "gemt" står nu i statusrollens farve. Kontrasten mod bunden er målt til 5,1:1, 5,2:1 og 4,8:1. På main var den 12–14:1. Det er over 4,5:1, men ikke meget, og det er skrift på 11 px.
- `ok` (`#77836D`) ligger tæt på de neutrale grå. Prikken for "Gemt" i personlighedsmatricen ligner prikken for "Ikke gemt" mere end før; det er teksten, der skiller de to nu.
- Med guld som accent kan rav ikke længere betyde "pas på" ved siden af accenten. I BodyRig har "kræver Fidelity-handling" derfor fået `danger`, som opmærksomhed allerede har i HUD og Mission Control. Det ændrer betydningen fra advarsel til fare og bør vurderes på en rigtig person.
- I VoiceRig bar tekstens farve tilstanden før. Nu gør kant og bjælke det.

**Forslag:** lad det stå sådan, til det er set på riggen. Hvis det ikke er tydeligt nok, foreslås stærkere statusroller tilføjet i JSON'en. Fladerne finder ikke på deres egne.

## Rækkefølge

| # | Flade | Arbejde | På gren | Holdt af test | Set | Kan lande |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Tokenkilden | `kaliv-ui-tokens.css` genereres fra JSON'en og gates | ModelRig #2571 | Ja: alle tokenfamilier med enheder, eksakte deklarationer, effektiv kaskade, hele fallback-stakken for skrifterne; strenge læses som de står, og en kommentar inde i en deklaration afvises | Beregnede værdier læst i Chrome for de tre temaer | Efter 2.0.21-manifestet (`scripts/` og `tests/` er i release-fingeraftrykket) |
| 2 | BodyRig Person Studio | Control room-laget erklærer ikke længere rollerne; alle farver er en Kaliv-rolle, Signal eller sort/hvid | BodyRig #1421 | Ja: roller én gang, ingen farve uden for listen, scripts kun gennem en lukket liste, kun filer i mappen indlæses; sider læses af en HTML-parser og som tekst | Syv faner med tom testperson; tilstande på syntetisk side | Efter manifestet (`597ed0be` er pinnet) |
| 3 | VoiceRig | Stylesheet på 17 roller; guld primærknap | VoiceRig #44 | Ja: samme kontrakt og samme læser | Komponenter med statisk markup; den kørende service på Linux (kun `warn`) | Efter manifestet (`6067684a` er pinnet) |
| 4 | Windows-klienten | 136 literaler i 7 filer fra messing til `gold.*`; derefter fjernes `brand.*` og `semantic.*` fra JSON'en, som DDR-001 foreskriver. Skrifter efter B4 | — | — | — | Efter V1-tagget. Kotlin kan kun kompileres i CI, og resultatet skal ses på Windows |
| 5 | Android | De 5 literaler uden for `ui/theme/` til roller | — | — | — | Efter V1-tagget |
| 6 | Kaliv VR | Afventer B1. #2403 og tokenfilen skal sige det samme, og `vr/Design/docs/design-tokens.*` må ikke være en anden kilde | — | — | — | Sammen med #2403 |
| 7 | Nest Hub | Afventer B1. Tre åbne draft-PR'er ændrer samme fil (KalivHub-Receiver #1, #4, #8); det bør lægges oven på den, der bliver hovedlinjen | — | — | — | Efter B1 |
| 8 | kaliv.dk | Afventer B1. Palette, og under mulighed 1 og 3 også logo og ikoner; hero-billedet under mulighed 1 | — | — | — | Efter B1 |
| 9 | LanguageRig | Fire farver i rapporten til roller | — | — | — | Når som helst |

Punkt 1 er uafhængigt af B1. Punkt 2 og 3 gælder under mulighed 1 og 3. Under mulighed 2 skal de omtones: VoiceRig har værdierne ét sted, BodyRig har dem som literaler i 24 filer.

Ingen af de tre PR'er har ACCEPT. Tre runder review var NO ACCEPT: 6319062986, 6319063081 og 6319063170 på de første heads; 6319192745, 6319192866 og 6319193008 på de næste; 6320237508, 6320237696 og 6320237862 på de tredje. Fundene fra tredje runde er lukket på nye heads, som ikke er reviewet.

I tredje runde skrev reviewet desuden: at det er rimeligt at fastlægge webbets fallback-skrifter i testen frem for i JSON'en; at det tilbageværende HUD-par kan stå som designforslag, når tilstandene også skilles af andet end farve; og at `good` og `bad` i VoiceRig på Windows er en senere fysisk validering, ikke en hindring for kodereviewet. Det er reviewets vurderinger, ikke beslutninger.

Hvad testene ikke kan se, og ikke lover: et navn, der først sættes sammen, når scriptet kører (`element["st" + "yle"]`, en streng-escape, et navn fra data), eller kode, der hentes og køres under kørslen. Kontrakten læser teksten i filerne. Den er sat for at stoppe en ny palet, der kommer af vane.

## Hvad denne DDR ikke ændrer

- DDR-001 står, indtil B1 er afgjort. Tokenværdierne er uændrede.
- Ingen flade lægges om. Det er farveroller, primærknap og mærke, ikke layout.
- Radier, afstande og skriftstørrelser er ikke målt på tværs og er ikke en del af forslaget.

## Hvad målingen ikke dækker

- Billeder er set, ikke målt. Af sitets ti billedfiler er `kaliv-ankh-640.webp`, `kaliv-icon-512.png` og hero-billedet set. VR-pakkens billeder i #2403 er ikke set; kun dens README og tokenfiler er læst.
- En literal kan være på token og alligevel bruges forkert, og omvendt. Tallet siger, hvor langt en flade er fra kilden, ikke om den ser rigtig ud.
- Åbne PR'er er gennemsøgt for `--kaliv-`-variabler i de fem repositories, sessionen havde adgang til. PR-grene i Kaliv, VisionRig, LanguageRig og KalivNexus er ikke læst.
- Intet er set på Windows, Pixel, Quest eller Nest Hub.

## Referencer

DDR-001 · `assets/design/kaliv-ui-guide/` · `brand/KALIV_BRAND_HANDOFF.md` · ModelRig #2571, #2403 · BodyRig #1421 · VoiceRig #44 · Kaliv issue #6 · dokumentationsgennemgangen 11/11 (#2371), hvis afgørelser ikke gentages her.

## Bilag A — målescriptet

Kun Pythons standardbibliotek. Læg de seks checkouts i én mappe, hver på sin SHA fra tabellen øverst (`git -C <repo> rev-parse HEAD`), og kør `python3 measure_surfaces.py <mappen>`.

```python
#!/usr/bin/env python3
"""Tæl farveliteraler pr. flade og hold dem mod kaliv-ui-tokens.json.

Brug: python3 measure_surfaces.py <mappe med checkouts>
Mappen skal indeholde ModelRig, Kaliv, KalivHub-Receiver, VoiceRig, BodyRig og
LanguageRig (store/små bogstaver er ligegyldige), hver på den SHA DDR-002 nævner.
"""
import collections, json, pathlib, re, sys

ROOT = pathlib.Path(sys.argv[1])
REPO = {p.name.lower(): p for p in ROOT.iterdir() if p.is_dir()}
TOKENS = REPO["modelrig"] / "assets/design/kaliv-ui-guide/kaliv-ui-tokens.json"

# (flade, repo, glob-mønstre, stier der udelades, notation)
SURFACES = [
    ("Android", "modelrig", ["android/app/src/main/java/**/*.kt"], ["/ui/theme/"], "compose"),
    ("Windows", "modelrig", ["desktop/composeApp/src/main/kotlin/**/*.kt"], ["KalivTokens.kt"], "compose"),
    ("Kaliv VR", "modelrig", ["vr/Assets/Scripts/*.cs"], [], "css"),
    ("kaliv.dk", "kaliv", ["site.css", "templates/**/*.html"], [], "css"),
    ("Nest Hub", "kalivhub-receiver", ["index.html"], [], "css"),
    ("VoiceRig", "voicerig", ["voicerig/ui/*.css", "voicerig/ui/*.html", "voicerig/ui/*.js"], [], "css"),
    ("BodyRig", "bodyrig", ["bodyrig/ui/*.css", "bodyrig/ui/*.html", "bodyrig/ui/*.js"], [], "css"),
    ("LanguageRig", "languagerig", ["src/languagerig/evaluate.py"], [], "css"),
]
CSS = re.compile(r"(?<![&\w])#([0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})\b"
                 r"|rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")
COMPOSE = re.compile(r"Color\(0x([0-9A-Fa-f]{8})\)")


def token_values(node):
    for value in node.values():
        if isinstance(value, dict):
            yield from token_values(value)
        elif isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6,8}", value):
            yield value.lstrip("#").upper()[-6:]          # AARRGGBB -> RRGGBB


def literals(text, notation):
    if notation == "compose":
        for match in COMPOSE.finditer(text):
            yield match.group(1)[2:].upper()               # AARRGGBB -> RRGGBB
        return
    for match in CSS.finditer(text):
        if match.group(1):
            digits = match.group(1)
            digits = "".join(c * 2 for c in digits) if len(digits) == 3 else digits
            yield digits[:6].upper()                       # RRGGBB[AA] -> RRGGBB
        else:
            yield "%02X%02X%02X" % tuple(int(match.group(i)) for i in (2, 3, 4))


on_token = set(token_values(json.loads(TOKENS.read_text(encoding="utf-8"))["color"]))
print(f"{'flade':12} {'filer':>5} {'literaler':>9} {'forskellige':>11} {'på token':>9} {'sort/hvid':>9}")
for name, repo, globs, skipped, notation in SURFACES:
    files = sorted({p for g in globs for p in REPO[repo].glob(g)
                    if p.is_file() and not any(s in p.as_posix() for s in skipped)})
    count = collections.Counter(c for p in files
                                for c in literals(p.read_text(encoding="utf-8", errors="replace"), notation))
    total = sum(count.values())
    hit = sum(n for colour, n in count.items() if colour in on_token)
    plain = count["000000"] + count["FFFFFF"]
    share = f"{hit} ({100 * hit / total:.0f} %)" if total else "0"
    print(f"{name:12} {len(files):5} {total:9} {len(count):11} {share:>9} {plain:9}")
```

Kørt 13/12 mod de seks SHA'er:

```text
flade        filer literaler forskellige  på token sort/hvid
Android        155         5           5   0 (0 %)         0
Windows         96       136          39 60 (44 %)         4
Kaliv VR         5        11          10 11 (100 %)         0
kaliv.dk        16        92          40   0 (0 %)        29
Nest Hub         1        41          35   0 (0 %)         1
VoiceRig         6        82          71   0 (0 %)         4
BodyRig         68       429         145  27 (6 %)        32
LanguageRig      1         4           4   0 (0 %)         0
```
