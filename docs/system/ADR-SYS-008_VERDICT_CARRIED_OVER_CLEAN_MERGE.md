# ADR-SYS-008: En dom følger med over en ren fletning af `main`

**Status:** UDKAST, 01-01-2027. Skrevet af Claude (analysesessionen) efter Anders' "Kør" 1/1 kl. 21:46 til at skrive scriptet og forslaget som en kladde-PR. Det er ikke vedtaget, og nummeret er et forslag: landinger følger HANDOFF, ikke dette udkast.
**Serie:** ADR-SYS (systemniveau). **Ejer:** Anders. **Berører:** alle agenter, der lander på `main`, og ChatGPT's review.
**Stopreglen (A4-005) gælder:** dokumentet og værktøjet lander først som udkast. Reglen træder først i kraft, når Anders har valgt i afsnit 6, og HANDOFF er ændret efter afsnit 5.

---

## 1. Kontekst

ChatGPT's dom er bundet til én commit. Repoet kører strict: en PR skal indeholde `main`s tip for at lande (`legacy-merge-tree-equivalence`). Lander en anden PR først, skal den accepterede PR flette `main` ind, og så får den "ny SHA og dermed ny ACCEPT og nyt go" (HANDOFF, "Sådan lander en PR på `main` nu", punkt 3).

Målt på landingerne fra 8/12 til 1/1 (204 landede PR'er, heraf 177 med mindst én ACCEPT):

- 61 reviews gjaldt et head, der kom efter et allerede accepteret head i samme PR (30 PR'er).
- 34 af dem, fordi der var lagt commits til efter dommen. 4, fordi begge sider havde ændret samme fil. 4, fordi headet havde taget noget andet end `main` ind (tog). Dem skal nogen læse, og det ændrer denne ADR ikke.
- **19 gjaldt en ren fletning af `main`** (12 PR'er): hver commit efter den accepterede er en fletning af `main`, PR'ens filer er byte for byte de accepterede, og resten er `main`.
- I de 19 fandt reviewet ingen nye kodefund. 18 endte ACCEPT. Én endte NO ACCEPT (#2647, review 6432207821), og dens egen tekst siger, at årsagen alene var et rødt krævet check på den nye SHA, "ikke et påvist nyt kodefund".
- Fra fletningen til delta-reviewet gik der i median 22 minutter, men i alt 24 timer. 19 af de timer lå ud over de cirka 27 minutter, CI alligevel bruger på det nye head. De lange ventetider er dem, hvor Anders ikke sad klar til at bære blokken til ChatGPT og dommen tilbage.

Delta-reviewet af en ren fletning gør i dag det samme hver gang, i hånden: det sammenligner træer og blob-id'er (se 6432207821 og 6585801089). Det er et mekanisk bevis, ført af en læser.

Mens det nye head venter, er `main` enten reserveret, så de andre venter, eller den flytter igen, og så gentager det sig. #2436 rekvalificerede syv gange 19/11 for byte-identisk indhold (HANDOFF). #2816 fik 1/1 ACCEPT kl. 16:41 og landede kl. 21:22, uden at en af dens fem filer blev ændret imens.

## 2. Beslutninger

**D1. Dommen følger med over en ren fletning.** Har ChatGPT givet ACCEPT på commit A, og er PR'ens head H en ren fletning af `main` oven på A (D3), gælder dommen på A som dom på H, når værktøjet svarer CARRIED på det valgte niveau (D4), og der ikke siden er kommet et NO ACCEPT på A eller på en commit mellem A og H.

**D2. Anders' klartegn er uændret bundet til én SHA.** `Kør merge <fuld sha>` skal stadig nævne det nye head; ADR-SYS-006 D2 står. Det, der følger med, er reviewets dom, ikke ejerens ord. De andre betingelser for landing er også uændrede: alle krævede checks og Stage B grønne på netop H, ingen åbne reviewtråde, og headet slået op via API.

**D3. "Ren" er det, `scripts/merge_up_proof.py` kan bevise ud fra git-objekterne:**

1. H indeholder A og `main`s tip.
2. Fra A til H findes kun fletninger af `main`: hver commit har præcis to forældre, PR'ens side først og en commit fra `main` som nummer to, og den nyeste tog netop det `main`-tip ind, der er slået op.
3. Ved hver fletning er hver sti, PR'en havde ændret, byte for byte og mode for mode, som den var før fletningen, og hver anden sti er, som den er på den `main`-commit, der blev flettet ind. Hver fletning dømmes, ikke kun det sidste træ.
4. `main` har ikke ændret nogen af PR'ens stier. En fil, begge sider har ændret, følger aldrig med, heller ikke når fletningen beholdt PR'ens udgave: så er `main`s ændring væk, uden at git siger et ord (HANDOFF, lektie 35).
5. Eneste undtagelse er de to genererede sider, `CURRENT_STATE.md` og `ACTIVATION_READINESS.md`, og kun når PR'en hverken har ændret generatoren eller den test, der vogter siden. Siden overlades så til den test, som de krævede checks kører på H.

Alt andet er ikke rent: en rebase, en squash, en løst konflikt, et tog, en commit lagt til. Der svarer værktøjet MANUAL eller REFUSED, og headet skal have et review som i dag.

**D4. Signaler og niveau.** Også når D3 holder, kan der være grund til, at en læser ser fletningen. Værktøjet leder efter fire signaler:

| Signal | Betydning | Kræver en læser fra niveau |
|---|---|---|
| S1 | `main` har ændret portene selv (`.github/`) | 2 |
| S2 | PR'en ændrer portene, og `main` har ændret noget, de kører (alt andet end prosa) | 2 |
| S3 | Den ene side nævner en fil, den anden side har ændret | 3 |
| S4 | `main` har ændret en fil i en mappe, hvor PR'en har ændret en | 3 |

Niveau 1 kræver aldrig en læser. Niveau 2 (forslaget) kræver en, når "grøn" kan betyde noget andet end, da PR'en blev accepteret: portene er ændret på den ene eller den anden side. Niveau 3 kræver også en ved navne og naboer. Signalerne fra niveau 3 skrives ud på alle niveauer, så den, der lander, kan bede om en læser alligevel.

**D5. Den, der lander, fører beviset.** Den lead, der lander, kører værktøjet umiddelbart før landing med de tre fulde SHA'er: A fra ChatGPT's review (`commit_id`), og H og `main`s tip slået op via API. Værktøjets sidste linje og review-id'et for dommen på A skrives i PR-teksten og i landingsnoten på #2275. Enhver anden session og ChatGPT kan køre det samme og skal få det samme svar.

**D6. Værktøjet læser kun.** Det kører intet fra de commits, det sammenligner, henter intet, ændrer intet og lander intet. Det afviser en shallow klon, en klon uden filindhold, grafts og replace-refs, og det tager ikke imod forkortede SHA'er eller grennavne. Det ved ikke, hvilken commit der blev accepteret, eller hvor `main` står; det slår den, der lander, op.

**D7. Det her ændrer ikke:** reviewet af indholdet (den første ACCEPT), review efter en ændring, landingsvinduer, tog, tag, release og fysisk validering.

## 3. Fravalgte alternativer

| Alternativ | Hvorfor ikke |
|---|---|
| Også Anders' klartegn følger med | Ejerens ord bliver ved én SHA. Et nyt ord koster én linje fra telefonen og er den sidste kontrol af, at netop dette head skal ind |
| Bevis på det sidste træ alene | En fletning, der ændrer en fil, og en senere, der lægger den tilbage, giver et rent sluttræ, men commits med andet indhold ender i `main`s historik |
| `git range-diff` eller patch-id | Viser, at PR'ens egne commits er uændrede, men ikke at resten er `main`, og ikke at `main` har ladt PR'ens filer være |
| En workflow, der læser ChatGPT's dom og sætter et check | Så skal en workflow afgøre, hvem der må give ACCEPT, og alle agenter og ChatGPT skriver fra samme konto (ADR-SYS-006, afsnit 4). Kan komme som et senere skridt |
| Merge-kø | Afvist af GitHub for bruger-ejede repoer (ADR-SYS-003, afsnit 9) |
| Drop delta-reviewet uden bevis | Så hviler det på, at den, der fletter, siger, det var rent (lektie 35) |

## 4. Konsekvenser

- **Positivt:** på de 24 dage ville niveau 2 have båret dommen i 10 af de 19 rene fletninger og niveau 1 i alle 19. Det er lige så mange ture mindre for Anders mellem sessionen og ChatGPT, og 7,7 henholdsvis 19 timers ventetid ud over CI.
- **Positivt:** beviset er det samme hver gang og kan gentages af alle. I dag afhænger det af, hvad det enkelte review nåede at slå op.
- **Risiko:** to ændringer, der ikke rører samme fil, kan stadig passe dårligt sammen, og det ser beviset ikke. Værnet er det samme som i dag: alle krævede checks og Stage B kører på netop det flettede head. Et delta-review kan i princippet fange mere end det. I de 19 målte tilfælde gjorde det det ikke, men 19 er få, og derfor er forslaget niveau 2 og ikke niveau 1.
- **Risiko:** signalerne går efter stier og navne, ikke efter forståelse af koden. De kan overse en sammenhæng, og de kan kræve en læser uden grund. Det sidste koster et delta-review som i dag.
- **Risiko:** den, der lander, giver værktøjet en forkert A. Værnet er D5: A er reviewets `commit_id`, slået op, og linjen står i landingsnoten, hvor andre kan gentage den.
- **Begrænsning:** en PR, der selv ændrer en workflow, kræver på niveau 2 en læser, så snart `main` har ændret andet end prosa. #2816 var sådan en: begge dens fletninger 1/1 havde stadig krævet et delta-review. Gevinsten ligger på PR'er, der ikke rører portene, mens `main` heller ikke gør det.
- **Ikke løst:** CI-tiden på det nye head (cirka 25 minutter) og Stage B efter "klar" (cirka 10 minutter efter #2816). Dem fjerner beviset ikke.
- **Ikke løst:** hvem der skrev en dom. Det er som i ADR-SYS-006.

## 5. Ændring i HANDOFF (først når Anders har valgt)

I "Sådan lander en PR på `main` nu", punkt 3, erstattes sætningen "Lander PR A, skal PR B flettes med `main` og får ny SHA og dermed ny ACCEPT og nyt go." af:

> Lander PR A, skal PR B flettes med `main` og får ny SHA og dermed nyt go. Dommen på det accepterede head følger med, når `python3 scripts/merge_up_proof.py --accepted <A> --head <H> --main <main>` svarer CARRIED på niveau 2 (ADR-SYS-008); ellers kræves ny ACCEPT. Værktøjets sidste linje skrives i landingsnoten.

## 6. Valg, Anders skal træffe

| # | Valg | Anbefaling |
|---|---|---|
| Q1 | Niveau: 1 (kun fakta), 2 (også en læser, når portene er ændret) eller 3 (også ved navne og naboer)? | 2. Niveau 1 bar alle 19 uden fund, men 19 er få. Niveau 3 bar kun 4 |
| Q2 | Direkte i kraft, eller først en skyggeperiode, hvor hver ren fletning får både beviset og et delta-review? | Direkte. De 19 målte fletninger er skyggeperioden: for hver af dem findes både beviset og et delta-review |
| Q3 | Skal ChatGPT sige ja til ordningen først? | Ja. Det er ChatGPT's dom, der føres videre |
| Q4 | Skal `scripts/landing_go.py` (ADR-SYS-006, udkast) senere kunne tage beviset som opfyldelse af sin betingelse 2? | Ja, som et særskilt skridt |
| Q5 | Skal en ændring, begge sider har lavet ens, følge med? | Nej i denne udgave. Det forekom ikke i de 61 |

## 7. Grundlag

- **Verificeret:** reglen i HANDOFF ("Sådan lander en PR på `main` nu", punkt 3) og ADR-SYS-006 D2 og afsnit 3, læst på `main` @ `f08e2dd5cc20e0af4674a262b48c5301f43b8822`.
- **Målt 1/1 via GitHub REST og en komplet klon:** alle PR'er landet fra 08-12-2026 04:50Z til 01-01-2027 20:22Z og deres reviews fra ejerens konto. For hvert review af et head, hvor en tidligere ACCEPT lå på en forfader til headet, er værktøjet kørt med forfaderen, headet og den `main`-commit, headet indeholdt. Tallene i afsnit 1 og 4 er derfra. Ventetiden er målt fra fletningens commit-tid til reviewets tidspunkt.
- **Kørt mod #2816:** A `4d2a8183d9a3477728842c9295d825ce6c0857e7`, H `dd8396b377ec3cdc4ff5ab9fb9bc9c3b0e9e8749`, `main` `a070ba9615c6a3ecab8c52d49923edd1e36d94b6`. Fakta holder over begge fletninger, `CURRENT_STATE.md` overlades til sin test ved den første, niveau 1 svarer CARRIED, og niveau 2 svarer MANUAL med S1 og S2.
- **Værktøjet:** `tests/workflow_merge_up_proof.py` på små repoer lavet med git selv. Antal tjek og mutationer står i PR-teksten, så tallene ikke ældes her.
- **Udledt:** dommene i de 61 reviews er læst maskinelt fra den linje, der nævner reviewets egen commit. Den ene NO ACCEPT blandt de 19 er læst i hånden. At 27 minutter af hver ventetid er CI, er et skøn ud fra kørslerne 1/1.
- **Ikke verificeret:** at signalerne fanger de sammenhænge, der betyder noget. At fordelingen fra 8/12 til 1/1 (slutspurten til V1 med mange CI-PR'er) ligner perioden med U1 til U5. Værktøjet har ikke været brugt i en landing.
- **Forudsætning:** en komplet klon (147 MB, få sekunder at hente 1/1). En shallow klon eller en klon uden filindhold afvises.
