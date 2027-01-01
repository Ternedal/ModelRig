# ADR-SYS-005: Stage B-kædens verdikt genbruges på identisk input

**Status:** UDKAST rev. 3, 24-12-2026. Skrevet af Claude i en chat-session efter Anders' retningsbeslutning 22-12-2026 kl. 23:30 (#2275, kommentar 7970211071): ja til genbrug på identisk input, men først efter V1. Dokumentet er ikke reviewet, og nummeret er et forslag. **Rev. 3 følger implementeringen** (afsnit 10): D2 til D6 er rettet til det, koden gør, afsnit 5 siger, hvilke kontrakttests der findes, og afsnit 6 er lagt om, så listen bevises i den PR, der indfører den.
**Rev. 10, 31-12-2026: autoriteten flyttes.** Afsnit 15 erstatter D5, D6 og D10's mekanik: verdikten læses af GitHubs egen kørselshistorik i beslutningsøjeblikket, ikke af en post i en cache. Anders valgte den vej 31/12 kl. 10:14 efter review 6562614488. Indtil afsnit 15 er koblet på workflowet, gælder det landede trin 1 uændret (skygge, afgør intet).
**Rev. 11, 31-12-2026: review 6573711101 (NO ACCEPT på rev. 10, fire fund).** Afsnit 15 er skrevet om: et ja kræver nu en hel og afklaret historik (D15.8 til D15.13). Reviewet fastholdt selve flytningen af autoriteten.
**Rev. 12, 31-12-2026: review 6574597588 (NO ACCEPT på rev. 11, fire smallere fund; P2-C og de to noter lukket).** Afsnit 15 læser nu historikken efter commit og ikke efter tidsrum (D15.9), et trin, der har vist rødt eller blev afbrudt, tæller med det samme (D15.3), formen på et svar holdes af både den, der laver det, og den, der læser det (D15.7), og tilstande, reglerne ikke kender, er ulæselige (D15.14).
**Rev. 13, 31-12-2026: review 6577070441 (NO ACCEPT på rev. 12, to afgrænsede restfund; de fire tidligere fund lukket eller næsten lukket).** De to veje til en kørsel holdes nu til én kontrakt, begge veje og på hvert felt, en beslutning hviler på (D15.9), og kædejobbenes tider har én regel (D15.15). `main`s linje er skrevet ned som det, den er: historikken, som den står nu, ikke en log over, hvor `main` har peget (D15.9, afgrænsning).
**Rev. 14, 31-12-2026: review 6578368502 (NO ACCEPT på rev. 13, to snævre restfund).** En afsluttet kørsels sidste ændring er nu en del af det, hver sammenligning af to svar holder kørslen op mod (D15.9, D15.11), og tidsreglen dækker hvert tidspunkt, et job viser (D15.15). Betingelserne for en senere aktivering er skrevet ned (trin 2).
**Rev. 15, 31-12-2026: koblingen som skygge (D15.16), efter ACCEPT på rev. 14 (review 6578730091).** De ni kædejob melder miljø, et job for sig selv spørger kørselshistorikken, og skyggejobbet holder svaret op mod kørslens udfald. Der udstedes, gemmes og slås intet op mere. Svaret afgør stadig intet.
**Rev. 16, 01-01-2027: review 6579505844 (NO ACCEPT på rev. 15, tre fund; det særskilte spørgejob støttes).** De to job kører nu `main`s egen kode, taget ud af `main`s git-objekter, og har ingen checkout: kandidaten er data (P2.1). Skyggen holder spørgerens miljø op mod det, den aktuelle kædes ni job selv meldte (P2.2). En notits siger, hvilken mekanisme den kommer fra, og optællingen tæller hver for sig (P2.3).
**Serie:** femte dokument i SYS-serien (efter ADR-SYS-001 til 004).
**Stopreglen (A4-005):** dokumentet lander først, kontrakttestene i afsnit 5 skrives røde derefter. Intet i afsnit 6 må lande før V1-manifestet er samlet og bestået.
**Målt på:** `main` @ `657f6f53ac1c5b3c0a704f7ac07c4acff304600e`, CI-kørsler 22/11–22/12, og en efterprøvning 23/12 (afsnit 9). Implementeringen i afsnit 10 er verificeret på `main` @ `c9c3eaa740e28a4fe42a2775cbc088defb2b4675` og siden rebaset uden konflikt til `123d5ba543d571c9dc8e2aeae80218347f04b4fa`.

---

## 1. Kontekst

Det, CI kalder Stage B, er en kontrakttest af DevControl-kæden. Det er ikke den fysiske Stage B på riggen (updater-kæden), og intet her rører den (ADR-SYS-002 D6).

Målt:

1. **Stage B koster 156 min i median (p90 182) pr. kode-head** og ca. 690 jobminutter. 325 fulde kørsler på 31 dage, heraf 114 på push til `main`. Uden Stage B tager kvalificeringen 9 min.
2. **Kørslen består af to led med meget forskellig pris.**
   - *Præfikset*: wrapper-tjekkene i `tests/workflow_stage_b_physical_gate.py` og pilot-kontrakterne til og med produkt-integrationsinventaret. Det tager ca. 7 sekunder i CI (kørsel 51135929578, admission-loggen kl. 18:27:44–18:27:51).
   - *Kæden*: ADR-DC-023 og frem, inklusive hele exact-task-kæden (admission-faserne og de 8 shards). Det er resten: ca. 32 min i admission plus 8 shards på 41–124 min.
3. **Kun præfikset læser produktkode.** Sporet 23/12: `backend/internal/httpapi/*.go` (mappen listes, 42 filer), `ControlCenterScreen.kt`, seks desktop-filer, `scripts/stage_b_physical_gate.py`, to filer i `tests/fixtures/` og `tests/workflow_physical_validation_final_gate.py`.
4. **Kæden læser kun DevControl-kernen**, så langt den er sporet: `devcontrol/**`, `docs/devcontrol/**` og `tests/support/rsi_*`. Eneste tredjepartspakke er `cryptography`. Dertil kommer fire kildefiler, som build-identity-kontrakten læser som tekst (set i kilden, linje 339–356), og hjælperen `tests/support/source_code.py`. Afsnit 9 siger, hvad der er sporet, og hvad der ikke er.
5. **13 % af landingerne siden 1/11 rørte kædens input** (27 af 206, med workflow-filerne og `worker/requirements.txt` talt med). 8 % rørte selve DevControl-kernen. De øvrige 87 % kørte kæden på uændret input.
6. **Cache-nøglen er head-SHA** (`modelrig-stage-b-admission-v1-<head_sha>`), så intet genbruges mellem commits.
7. **Strict-kravet består, og merge queue er ikke en mulighed på et brugerejet repo** (ADR-SYS-003 afsnit 9). Hver landing gør de andre PR'er `behind`, og hvert synk koster en ny Stage B. 42 % af de mergede PR'er siden 22/11 har mindst ét synk-merge fra `main`.

Punkt 2–4 betyder, at den dyre del af Stage B er en funktion af få filer, der sjældent ændres, mens den del, der afhænger af produktet, er næsten gratis.

## 2. Beslutninger

**D1. Stage B deles i to led med hver sin regel.** Præfikset kører på hvert head, som i dag. Kæden kører fuldt, når dens input er ændret, og genbruger ellers en eksisterende verdikt. `stage-b-verdict` er fortsat den ene status, landingsreglen læser.

**D2. Kædens input er en tracket liste, ikke en heuristik.** `stage_b_chain_inputs.txt` i repo-roden, én rod-forankret glob pr. linje (samme dialekt som ADR-SYS-002 D2). Listen læses fra den commit, der kvalificeres, aldrig fra arbejdstræet. Indhold:

```
devcontrol/**
docs/devcontrol/**
tests/support/rsi_*
tests/support/source_code.py
tests/workflow_stage_b_physical_gate.py
backend/internal/httpapi/build_identity.go
backend/internal/httpapi/system_status.go
worker/app/build_identity.py
scripts/stamp_build_identity.py
stage_b_chain_inputs.txt
scripts/stage_b_chain.py
scripts/release_fingerprint.py
scripts/stage_b_cache_manifest.py
.github/workflows/_stage_b_slices.yml
.github/workflows/exact-head-qualification.yml
worker/requirements.txt
```

Listen selv, værktøjet der fortolker den, dispatcheren og workflow-filerne er input. En ændring i dem udløser fuld kørsel, og værktøjet afviser en liste, der ikke dækker dem. En linje, der ikke rammer nogen fil, afvises også, så en omdøbning ikke stille tømmer listen.

**D3. Kædens fingerprint beregnes fra Git-objekterne.** SHA-256 over `(mode, sti, objekt-id)` for hver tracket fil, listen rammer, i sorteret rækkefølge, læst med `git ls-tree -r <sha>`. Det er samme postformat som `scripts/release_fingerprint.py` (ADR-SYS-002 D1), men over en inklusionsliste. To commits med samme fingerprint giver kæden byte-identisk input. Miljøet er en del af cache-nøglen og af verdikten: runnerens `ImageOS` og Python-versionen med patch-nummer. Runner-imagets version er ikke med (Q7).

**D4. Kædens processer kører i en mappe, der kun indeholder listen.** `scripts/stage_b_chain.py materialize` skriver netop listens filer fra commit'en til en tom mappe, og admission-kæden og alle shards kører dér. Hver fil er det Git-objekt, fingerprintet nævner, uændret: `.gitattributes`, konvertering af linjeskift, `export-subst` og `export-ignore` gælder ikke, for de afgøres af filer uden for listen. Kun almindelige filer kan være input; et link eller en submodul-pegepind afvises. Så er inputmængden bevist ved konstruktion: en afhængighed uden for listen bliver en rød kørsel i den PR, der indfører den, ikke et hul. Præfikset kører i det fulde checkout. `worker/requirements.txt` er input, så længe jobbene installerer fra den; den kan udgå, hvis kædejobbene i stedet installerer `cryptography` fra pinnen i `devcontrol/pyproject.toml`.

**D5. Kun grønne push til `main` udsteder verdikter.** Grønt betyder, at hvert job, kvalifikationskørslen kører på et push, er grønt: `exact-head-core`, Stage B og `stage-b-verdict`. `release-class` kører kun på pull requests og er derfor sprunget over på et push; det må være sprunget over eller grønt, men ikke rødt (afsnit 10b). Andre workflows på samme commit indgår ikke, for kædens dom afhænger kun af kædens input (D4), og en rød test uden for kæden siger intet om den (Q13). Verdikten gemmes med `actions/cache`. Nøglen er miljø og fingerprint efterfulgt af den udstedende kørsel, og opslaget sker på præfikset (`restore-keys`), fordi en cache-nøgle kun kan skrives én gang: en verdikt, der er blevet for gammel, skal kunne afløses af en nyere. GitHubs cache-scope gør, at en PR-kørsel kan læse `main`s caches, men ikke andre PR'ers, og at `main` ikke kan læse en PR's (GitHub Docs, "Dependency caching reference"; ikke prøvet i dette repo). Verifikatoren håndhæver samme regel med `--allowed-ref refs/heads/main`. En PR, der ændrer kædens input, kører kæden fuldt. At den kan genbruge sin egen verdikt ved senere synk, er ikke med i første udgave.

**D6. Alt andet end en verificeret verdikt betyder fuld kørsel.** Verifikatoren beregner selv fingerprintet for den commit, der kvalificeres, og afviser på den første af disse regler, der ikke holder: form (præcis de tolv felter), skema, digest over indholdet, `mode = full`, fingerprint, listens hash, miljø, fuld kilde-SHA, tilladt ref, kørsels-id, at netop kædens ni jobs alle er `success`, tidsstempel (gyldigt og ikke i fremtiden) og alder (højst 14 dage). Hver afvisning navngiver sin regel. Ingen fil, ulæselig fil eller afvisning giver fuld kørsel. Digesten beskytter mod en beskadiget fil, ikke mod en forfalsket; tilliden til, hvem der har skrevet verdikten, kommer fra cache-scopet i D5.

**D7. Release-kandidaten får altid fuld kørsel.** Gate 1 (`software_exact_green`) accepterer kun en verdikt med `mode = full` på præcis pin-SHA'en. Det samme gælder `physical-proof/**` og tags.

**D8. `main` kører kæden fuldt én gang i døgnet**, også på uændret input. Det fanger drift i runner-image og Python-patch, som fingerprintet ikke ser.

**D9. Dokumentet aktiverer ingenting og ændrer ikke, hvad kæden beviser.** Ingen kontrakt fjernes eller lempes. Kun hvornår den samme dom regnes forfra, ændres.

## 3. Fravalgte alternativer

- **Genbrug på identisk træ alene.** Det fjerner kun dobbeltkørslen på `main` efter merge. Et synk ændrer træet, så synk-sløjfen koster det samme. D3 dækker tilfældet: identisk træ giver identisk fingerprint.
- **Hash af de filer, kæden læste, uden udtyndet checkout.** Usundt. `tests/` og `tests/support/` står på `sys.path`, så en ny fil dér kan skygge for et modul, kæden importerer, uden at nogen læst fil er ændret.
- **`paths:`-filter i workflowet.** Samme hul, og en sprunget kørsel er ikke en grøn status.
- **Flere shards.** Kø på runnere er ubetydelig (p90 0,3 min). Bedre balance giver højst ca. 35 min, og admission står stadig i serie.
- **Flyt DevControl ud af repoet nu.** Samme virkning, men en flytning midt i V1. Listen i D2 er den grænse, en senere flytning skal skære efter.
- **Organisation og merge queue (ADR-SYS-003 valg A).** Løser en anden ting. En kø-kandidat ville stadig koste en fuld Stage B uden denne ADR.
- **Gør kæden hurtigere i stedet.** Et supplement, ikke en erstatning: se afsnit 9, punkt 8 og 9. Tre af admission-kontrakterne kan formentlig gøres næsten gratis, men de dybe kontrakter har et andet mønster, og hele kæden er ikke målt. Ejes af Sol.

## 4. Konsekvenser

- **Positivt:** en typisk landing går fra ca. 2,6 timer til 10–20 minutter i kvalificering (udledt: 87 % af landingerne ville have genbrugt). Et synk med `main` koster det samme som en kladde. Strict-kravet kan blive stående uden kø.
- **Positivt:** kædens afhængigheder står ét sted og håndhæves af checkoutet.
- **Pris:** en liste at vedligeholde. Fejl i listen viser sig som rød kæde i det udtyndede checkout.
- **Pris:** en PR, der ændrer kædens input, betaler stadig to fulde kørsler (PR og `main`), som i dag.
- **Risiko:** miljødrift mellem verdikt og genbrug. Dæmpet af miljønøglen (D3), 14-dages grænsen (D6) og døgnkørslen (D8).
- **Risiko:** en PR, der svækker selve genbrugslogikken. Værktøjet og workflow-filerne er input (D2), så PR'en selv kører kæden fuldt, og kontrakttest 2 og 3 låser strukturen. Værnet er det samme som i dag: review.
- **Uændret:** fysisk evidens, freeze-reglerne, gate 10, og hvad en release kræver.

## 5. Kontrakttests

| # | Test | Status 24/12 |
|---|---|---|
| 1 | **Fingerprint.** En ændring under hver linje i listen flytter fingerprintet; ændringer uden for listen og et snavset arbejdstræ gør ikke. Listen læses fra commit'en. `materialize` skriver netop listens filer. | Skrevet: `tests/workflow_stage_b_chain_fingerprint.py` |
| 2 | **Workflow-struktur.** Admission kører som præfiks og kæde; kæden og alle shards kører i den materialiserede mappe; skyggejobbet kan ikke fejle, og `stage-b-verdict` afhænger ikke af det. | Skrevet som tekst-pins i test 3's fil. Delen om, at `stage-b-verdict` accepterer en verificeret verdikt, hører til trin 3 og er ikke skrevet |
| 3 | **Verdikt-verifikatoren.** Hver regel i D6 afviser for sig, også når forfalskningen er konsistent (digesten genberegnet). Mutationssweep over værktøjet. | Skrevet: `tests/workflow_stage_b_chain_verdict.py`. Sweep: se afsnit 10 |
| 4 | **Udtyndet kørsel.** Én fuld kæde i den materialiserede mappe er grøn. | Delvist: admission-kæden er grøn lokalt, og 7 af 12 kontrakter i shard `midchain-1` (afsnit 10). De otte shards sker i CI på den PR, der indfører opdelingen (afsnit 6, trin 1) |
| 5 | **Gate 1.** Pin-SHA med genbrugt verdikt giver FAIL; `mode = full` på præcis pin-SHA giver PASS. | Ikke skrevet. Hører til trin 3 |
| 6 | **Skyggeperioden** er dokumenteret: antal kørsler, hvor genbrug ville være sket, og at ingen af dem endte røde. | Optællingen er bygget 25/12: `scripts/stage_b_shadow_report.py` med `tests/workflow_stage_b_shadow_report.py` (afsnit 11a). Selve perioden kan først ske efter trin 1 |

## 6. Implementering (efter V1)

**Trin 1. Liste, værktøj, opdeling og skygge i én PR.** Admission-slicen deles i præfiks og kæde; kæden og alle shards kører i den materialiserede mappe; skyggejobbet beregner fingerprint, slår en verdikt op og sammenligner med den kørsel, der lige er sket. Intet genbruges: kæden kører fuldt som i dag. PR'ens egen Stage B er beviset for listen. Er den rød, fordi kæden mangler en fil, rettes listen i samme PR.

**Trin 2. Skyggeperiode.** Grønne push til `main` udsteder verdikter. Hver PR-kørsel skriver i sit job-resumé, om den ville have genbrugt, og om det stemmer med den faktiske dom, og siger det samme i én notits på skyggejobbets check-run, så perioden kan tælles med `scripts/stage_b_shadow_report.py` uden at læse logs. Ét `disagree` betyder, at listen eller miljønøglen er forkert, og trin 3 stopper, til det er forklaret.

**Trin 3. Genbrug slås til.** Kædejobbene springes over, når verifikatoren siger ja, og `stage-b-verdict` accepterer den verificerede verdikt. Kræver Anders' go efter skyggeperioden.

**Trin 4. Gate 1 og døgnkørslen** (D7, D8) lander sammen med trin 3 eller før.

Rev. 2 havde listens bevis som et selvstændigt første trin via `workflow_dispatch`. Det er lagt sammen med skyggen, fordi PR'ens egen kørsel giver samme bevis uden en ekstra kørsel på 690 jobminutter.

## 7. Valg, Anders skal træffe

| # | Spørgsmål | Forslag |
|---|---|---|
| Q1 | Skyggeperiodens længde | 1 uge eller 30 kørsler, hvor genbrug ville være sket. Optællingen holder det sådan: ingen `disagree`, og enten 30 `agree` eller 7 døgn mellem første og sidste udsagn med mindst én `agree` |
| Q2 | Højeste alder for en verdikt | 14 dage |
| Q13 | Hvad er et grønt push i D5 | Hele kvalifikationskørslen grøn: de tre job, et push kører, og `release-class` sprunget over eller grøn. Andre workflows på commit'en indgår ikke. Kræves de også, stopper en ustabil test uden for kæden udstedelsen, og skyggejobbet skal læse commit'ens checks gennem API'et |
| Q3 | Fuld kørsel på release-kandidaten | Ja (besluttet 22/12) |
| Q4 | Døgnkørsel på `main` | Ja |
| Q5 | Hvem ejer listen | Sol for kædens stier, Foundation Lead for workflow-delen |
| Q6 | Skal en PR vente på `main`s igangværende kørsel i stedet for at starte sin egen | Nej i første udgave; kan tilføjes senere |
| Q7 | Runner-imagets version i nøglen | Nej. En PR, der ikke rører kædens input, kan ikke ødelægge kæden; drift i imaget fanges af døgnkørslen. Med ja falder genbruget i de dage, GitHub ruller et nyt image ud |

## 8. Hvad dokumentet bevidst ikke gør

- Det ændrer ikke kædens kontrakter, DevControls dvale eller `production_activation`.
- Det rører ikke den fysiske Stage B, Stage A eller gate 10.
- Det gør ikke kæden hurtigere. En fuld kørsel koster det samme som før.
- Det fjerner ikke ACCEPT eller Anders' go på en landing.
- Det dækker ikke søsterrepoerne.

## 9. Efterprøvning 23/12

**Metode**

1. Admission-leddet kørt i det fulde repo på `657f6f53` med en audit-hook, der logger hver åbnet fil, mappe-listing og underproces pr. proces.
2. Statisk lukning fra exact-task-driveren: imports, `ROOT /`-udtryk og sti-konstanter i 340 Python-filer.
3. En udtyndet kopi med kun listen fra D2 (811 af repoets 3.664 filer). Kontrakter kørt i den under `strace` på alle fil-kald, så også forsøg på at åbne en manglende fil kan ses.
4. Git-historikken på `main` siden 1/11: hvor mange landinger rører listen.
5. `cProfile` på den korteste exact-task-kontrakt.

**Verificeret**

1. Præfikset læser 54 repo-filer uden for `devcontrol/`, `docs/devcontrol/` og `tests/support/`, og alle ligger før ADR-DC-023 i kørslens rækkefølge. ADR-DC-023, 024 (to kontrakter) og 025 bestod bagefter hver for sig i den udtyndede kopi uden ét forsøg på en fil uden for listen.
2. Fire exact-task-kontraktprocesser sporet i det fulde repo: tre kørte til ende og bestod; den fjerde (driveren for ADR-DC-032 til 033) kørte stadig efter 71 minutter, da jeg stoppede. De læste 147 forskellige repo-filer, og ingen lå uden for `devcontrol/**`, `docs/devcontrol/**` og `tests/support/rsi_*`.
3. I den udtyndede kopi: exact-task-kontrakten for execution authorization bestod. ADR-DC-027 nåede 7 minutter ind i exact-task-kæden, build-identity-kontrakten kørte 45 minutter, og workspace-snapshot-kontrakten 7 minutter, alle stoppet af min tidsgrænse og ikke af en fejl. På tværs af kørslerne blev 313 filer i kopien rørt, der var 0 forsøg på repo-filer uden for listen og 0 adgange til det rigtige repo.
4. Statisk: 451 filer i kædens lukning, 16 uden for kernen. 9 via import, 2 via `ROOT /`-udtryk (de to Go-filer i D2) og 5 som sti-konstanter.
5. Kædens kode bruger ikke arbejdsmappen (0 af 340 filer), og dens mappe-vandringer går over midlertidige mapper. Underprocesserne i sporet kørte i midlertidige mapper under `/tmp`, ikke i repoet.
6. Kun `cryptography` blev læst fra site-packages.
7. 27 af 206 landinger siden 1/11 (13 %) rørte listen inkl. workflow-filer og `worker/requirements.txt`. 16 (8 %) rørte DevControl-kernen.
8. Profil af den korteste kontrakt (85 s i CI): 240 mio. funktionskald, 1,54 mio. kald til `json.dumps` og lige så mange SHA-256. JSON-kodningen er godt en tredjedel af tiden. De 1.535.897 kald gav 26 forskellige resultater.
9. Lokalt forsøg med en indholdsnøglet cache om `from_mapping` (kun i min kopi): execution authorization, revalidation observation og admission nonce reuse faldt fra 85, 328 og 1.259 sekunder i CI til ca. 0,1 sekund hver med samme dom. En svækket regel i kopien blev stadig fanget (én regel prøvet). Build-identity-kontrakten blev ikke færdig på flere minutter med cachen; dér genlæser lagenes `get()` laget under sig.

**Udledt**

- At de 87 % kan genbruge. Det forudsætter, at listen holder for hele kæden.
- At de fem sti-konstanter (`CURRENT_STATE.md`, `VERSION`, `ControlCenterScreen.kt`, `server.go`, `ControlCenterDialog.kt`) er fixtures og ikke læses af kæden. De står i moduler, præfikset bruger, og ingen sporet kædeproces åbnede dem.
- At build-identity-kontrakten kun behøver de fire filer. Den nåede ikke til de linjer, hvor de læses.
- At de dybe kontrakter er langsomme af samme grund som den profilerede.

**Ikke verificeret**

- Hele kæden i udtyndet checkout. Den koster ca. 690 jobminutter, og her var der to kerner. 5 af kædens kontrakter er kørt til ende i kopien og 3 delvist; exact-task-kæden alene har 102. Trin 1 i afsnit 6 er netop den kørsel, og den afgør listen.
- Cache-scopet i D5 i dette repo.
- Python 3.12 lokalt mod 3.12 i CI, men ikke samme runner-image.

## 10. Implementering 24/12 (lokal gren, ikke pushet)

Grenen `prep/stage-b-chain-verdict-reuse` indeholder trin 1 fra afsnit 6. Den er bygget og verificeret på `main` @ `c9c3eaa7` og rebaset 24/12 til `123d5ba5`, efter at #2689 og #2692 var landet. Ingen af de to landinger rørte kædens input: fingerprintet er det samme før og efter. Intet af det er kørt i GitHub Actions.

**Hvad der findes**

- `stage_b_chain_inputs.txt` og `scripts/stage_b_chain.py` (kun standardbiblioteket): `fingerprint`, `inputs`, `materialize`, `verdict-create`, `verdict-verify`, `shadow`.
- `tests/workflow_stage_b_physical_gate.py`: `MODELRIG_STAGE_B_PART` vælger `prefix` eller `chain` inden for admission-slicen. Uden variablen kører slicen udelt som før.
- `_stage_b_slices.yml`: admission kører præfiks og kæde som to trin, kæden og shards i den materialiserede mappe, og workflowet melder præfiksets udfald ud. `exact-head-qualification.yml`: jobbet `stage-b-chain-shadow`.
- To kontrakttests (afsnit 5, test 1 til 3) og `CURRENT_STATE.md` regenereret.

**Verificeret lokalt**

- **Kontrakttests:** `tests/workflow_stage_b_chain_fingerprint.py` 111 tjek og `tests/workflow_stage_b_chain_verdict.py` 316 tjek, alle grønne.
- **Mutationssweep over `scripts/stage_b_chain.py`:** 329 mutanter, 307 fanget. Ingen af de 22 overlevende ændrer en afgørelse: 14 er JSON-indrykning i udskrifter, 3 er hjælpeteksten, 4 er ækvivalente (placering i `sys.path`, `maxsplit`, en tæller der kun læses som nul eller ikke-nul, mikrosekunder der skæres væk), og 1 er en defensiv gren i listeparseren, der ikke kan nås i dag.
- **26 håndvalgte strukturmutationer** af de to workflows, dispatcheren og listen (fx et udkommenteret `continue-on-error`, et niende shard, kæden i fuldt checkout, udstedelse på en anden ref): alle fanget.
- **Admission-kæden kørt til ende i den materialiserede mappe** (818 filer, ingen `.git`) under `strace`: exit 0. ADR-DC-023, 024 (to kontrakter), 025 og 026 bestod, og under 026 de fire exact-task-processer i admission-slicen: execution authorization 157 s, revalidation observation 563 s, admission nonce reuse 3.155 s og driveren for ADR-DC-032 til 033 3.610 s (to kerner, delt med andre job). 167 stier brugt i mappen, 0 forsøg på filer, der findes i det fulde repo, men ikke i listen, 0 adgange til det rigtige repo, og ingen `git`-proces. Driveren er den proces, der ikke nåede til ende 23/12.
- **Præfikset** kørt for sig i det fulde repo: exit 0 på ca. 10 sekunder med samme 26 PASS-linjer, også uden `MODELRIG_BIN` og uden cache-rod.
- **Repoets egne gates:** alle `tests/workflow_*.py` undtagen dispatcheren kørt på grenen. De eneste tre, der fejler, fejler også på uændret `main` i samme miljø, fordi de kræver `pwsh`, som ikke findes dér. `workflow_gates_read_code` fangede undervejs, at de nye tests læste kilde som rå tekst; de læser nu gennem `code_of()`, og rå-tjek-tallet er uændret 150.
- **Skyggejobbets shell** fangede under den lokale kørsel en fejl: runnerens bash har `-e`, så exit 3 (uenighed) afsluttede trinnet før rapporten. Rettet og låst af en test.
- **Hvem kalder `_stage_b_slices.yml`:** `exact-head-qualification.yml` (PR og push til `main`), `_tests.yml` (fra `ci.yml` kun ved `workflow_dispatch`, fra `build-and-release.yml` altid) og `agent3-full-diagnostics.yml` (kun `workflow_dispatch`). Genbrug vil kun ligge i den første, så en release kører altid kæden fuldt.

**Delvist prøvet lokalt**

- Shard `midchain-1` i den materialiserede mappe 24/12: 7 af 12 kontrakter bestod. De 5 øvrige ramte driverens grænse på 1.800 s pr. kontrakt (exit 124), både med og uden `strace`; sandkassen er omkring 3 gange langsommere end CI-runneren på de kontrakter. Ingen fejlede på en manglende fil, og sporet har 0 opslag efter filer, der findes i det fulde repo, men ikke i listen. Det er ikke et bevis for shard'et.

**Udledt**

- At skyggejobbets cache-opslag og -lagring virker som skrevet. Shell-trinene er kørt lokalt, taget direkte fra workflow-filen, mod et kasseret repo i seks scenarier; de to `actions/cache`-trin var erstattet af en mappe.
- At et kaldt workflows resultat kun er `success`, når hvert job i det lykkedes. `--all-jobs` hviler på det, og testen låser, at det kaldte workflow kun har kædens jobs.
- At Go-buildet i Stage B-jobbene er overflødigt: `MODELRIG_BIN` nævnes ikke i dispatcheren, gate-scriptet, `tests/support/rsi_*` eller `devcontrol/`, og præfikset bestod uden variablen. Ikke fjernet her.

**Ikke verificeret**

- De otte shards i den materialiserede mappe (resten af kontrakttest 4). Lokalt er admission-kæden kørt til ende dér, og 7 af 12 kontrakter i ét shard.
- Alt, der kræver GitHub: cache-scope, `restore-keys` vælger nyeste, under-actions `actions/cache/restore` og `/save` på den pinnede commit, `ImageOS` på runneren, og at et job, hvor alle trin har `continue-on-error`, altid ender `success`.

**Kendte svagheder**

- Skyggejobbet beregner miljønøglen på sin egen runner, ikke på de runnere, kæden kørte på. Under udrulning af et nyt runner-image kan de være forskellige.
- Stopreglen siger dokument først, røde tests derefter. Grenen har dokument, tests og implementering samlet og må deles op, hvis reglen skal følges bogstaveligt.

## 10a. Efter review 6542977432, 29/12

ChatGPT's review af `2a71734112b37f4b0780e2e486de44d04051c8cf` gav tre blokerende fund. Alle tre er rettet på grenen.

- **Samme fingerprint kunne give forskellige bytes.** `materialize` brugte `git archive`, som læser `.gitattributes`; den fil ligger uden for listen. Nu skrives de Git-objekter, fingerprintet nævner, og hvert objekt hashes mod sit id, før noget skrives. På dagens head giver de to måder de samme 820 filer, byte for byte, så den lokale kørsel af admission-kæden i afsnittet ovenfor gælder stadig.
- **Et rødt push til `main` kunne udstede en verdikt, hvis kæden var grøn.** Skyggejobbet venter nu på alle fire andre job, og udstedelsen kræver, at hvert af dem er grønt (D5, Q13).
- **Skyggejobbets tidsgrænse kunne gøre kørslen rød.** Hvert trin har nu sin egen tidsgrænse ved siden af `continue-on-error`, jobbets grænse er længere end trinenes tilsammen, og jobbet har selv `continue-on-error`.

**Efterprøvet lokalt:** betingelserne læses ikke længere som tekst; testen regner udstedelsens betingelse ud for hver kombination af hændelse, ref, opslag og de fire jobs udfald (20.480 tilfælde). `workflow_stage_b_chain_fingerprint` 126 kontroller, `workflow_stage_b_chain_verdict` 386. 12 håndlavede brud på workflowet og 8 på `materialize` blev alle fanget; de nye tests er røde mod den reviewede kode.

**Ikke verificeret:** isolationen i en rigtig Actions-kørsel. Skyggejobbet springes over på en kladde. At en kørsel forbliver grøn, når et job med `continue-on-error` rammer sin tidsgrænse, står i GitHubs dokumentation og er ikke prøvet her.

## 10b. Efter den første kørsel på main, 29/12

Trin 1 landede 29/12 kl. 20:05 (tog #2772, `main` @ `fa7354d85c0fabfe2c100ceff5a42dc5dbf7ff7d`). Kørslen på det push blev grøn kl. 22:38 (kørsel 52592624922), og skyggejobbet **udstedte ingen verdikt**: trinene, der udsteder og gemmer, blev sprunget over.

- **Fejlen.** Rettelsen efter review 6542977432 (10a) krævede `success` fra alle fire job, skyggejobbet venter på. Et af dem, `release-class`, kører kun på pull requests og merge groups. På et push er det sprunget over, så betingelsen kunne aldrig blive sand, og ingen kørsel på `main` ville nogensinde have udstedt en verdikt. Skyggeperioden kunne ikke have givet én eneste `agree`.
- **Hvorfor testen ikke fangede den.** Testen regnede betingelsen ud for 20.480 kombinationer, men mod min egen regel (fire gange `success`), ikke mod det, GitHub faktisk leverer på et push. Hvilke job et push kører, læste den af linjen efter jobbets navn, og `release-class` har sin betingelse over flere linjer.
- **Rettelsen.** `release-class` må være sprunget over eller grøn, ikke rød. De tre job, et push kører, skal stadig være grønne. Testen regner nu ud af hvert jobs egen betingelse, hvilke job et push kører, og låser, at netop de udfald, kørsel 52592624922 havde, udsteder en verdikt.
- **Prøvet lokalt mod de rigtige commits, med workflowets egne kommandoer:** udstedelse på `fa7354d8` giver en verdikt; opslaget på samme commit siger `reusable` og `agree`; opslaget på næste togs head (`aacadfda`, ingen af dets filer står på listen) siger det samme; og et andet miljø afvises på reglen `environment`.
- **Ikke verificeret:** trinet, der gemmer verdikten i Actions' cache. Det har stadig aldrig kørt, og det kan først ses på det første grønne push til `main`, efter at denne rettelse er landet.

## 11. Efterprøvning mod historikken 25/12

Listen i D2 er lagt hen over de commits, der faktisk fik en fuld Stage B-kørsel, og over decembers fejlede kørsler. Tallene er hentet fra GitHub 25/12 og kan regnes efter med målesættet `Kaliv-maalinger-kit.zip` (`reuse_retro.py`, `history_test.py`).

**Hvor meget ville være genbrugt.** 16/12 til 24/12, fulde kørsler (færdige, over 60 minutter):

| Mål | Tal |
|---|---|
| Fulde kørsler | 149, i alt 372 runner-timer |
| Samme kæde-input som en tidligere grøn `main`-kørsel (det D5 og D6 tillader) | 132 (89 %), i alt 331 runner-timer |
| Samme kæde-input som en hvilken som helst tidligere grøn kørsel | 143 (96 %) |
| Gange kædens input ændrede sig på `main` | 3: 17/12 (`worker/requirements.txt`), 18/12 og 20/12 (`tests/support`, `docs/devcontrol`) |
| Længste check uden for Stage B på en landet commit (#2692) | 15,5 minutter, mod 37 plus 93 for Stage B |

**Har kæden nogensinde fejlet på input, den allerede havde bestået?** Alle 46 fejlede kørsler i december er gennemgået, og loggen er læst for hvert Stage B-job, der fejlede i et rigtigt trin. Det var seks, og alle seks lå på kæde-input, som en tidligere grøn `main`-kørsel havde:

| Antal | Hvad fejlede | Betydning |
|---|---|---|
| 4 | `rsi_pilot_product_integration_inventory_contract`: en udvalgt produktfil var ændret uden at være bundet, fx `backend/internal/httpapi/server.go` | Kontrakten læser filer uden for listen. Den ligger i præfikset (D1), som kører på hvert head, og fejlede efter et minut. Alle fire var blevet fanget med genbrug slået til |
| 2 | `rsi_pilot_exact_task_post_release_attestation_contract.py` ramte sin tidsgrænse på 3600 sekunder (7/12 og 13/12) | En tidsfejl på en langsom runner, ikke en indholdsfejl. En genbrugt grøn verdikt havde været rigtig |
| 0 | En kæde-kontrakt, der fejlede på indhold med uændret kæde-input | Ingen modeksempler mod listen |

**Hvad det viser:**

- D1 er nødvendig, ikke en detalje. Et genbrug af hele Stage B på kædens fingerprint havde ladet de fire passere, også den commit 20/12, der måtte rulles tilbage.
- Ingen kørsel i december taler imod listen. Det beviser den ikke; skyggeperioden i afsnit 6 er stadig beviset.
- Tidsgrænsen er en selvstændig kilde til røde kørsler på uændret input. Kontrakten tog 1736 til 3458 sekunder på 17 grønne `main`-kørsler, alt efter runneren, og 3410 på `123d5ba5`. Det hører til #1682.

**Forbehold:** listen fra 24/12 er lagt bagud i tid, og kæden kan have læst andre filer dengang. De første dage i perioden tæller for lavt, fordi tidligere grønne kørsler ligger uden for udsnittet. Runner-timerne er hele kørslens længde, ikke kun kædens del.

## 11a. Skyggeperiodens optælling, 25/12 (lokal gren, ikke pushet)

Hører til trin 1 og 2 og ligger som fjerde commit på grenen `prep/stage-b-chain-verdict-reuse`. Uden den kan skyggeperioden kun tælles ved at læse job-logs.

**Hvad der findes**

- Skyggejobbet skriver sit udfald som én notits på sit check-run (`stage-b-chain-shadow`: `agree`, `disagree`, `would-miss` eller `not-comparable`, med opslag, regel og kørslens resultat). `scripts/stage_b_chain.py` ejer formatet: det skriver linjen (`shadow-notice`) og læser den igen, og en rapport, der ikke hænger sammen, skrives ikke.
- `scripts/stage_b_shadow_report.py --since <dato>` læser notitserne for en periode, tæller dem og holder tallet mod Q1. Skyggejobbets advarsel tæller som `disagree`, uanset notitsen og også uden, så en gren fra før notitsen ikke kan skjule en uenighed. Exit 0: kriteriet er nået; 10: ikke endnu; 20: mindst én `disagree`; 1: intet brugbart svar; 2: ubrugelige argumenter. Værktøjet læser kun og slår ingenting til. Det er ikke input til kæden.

**Verificeret lokalt**

- `tests/workflow_stage_b_shadow_report.py` 105 tjek mod en falsk GitHub, og `gh` erstattet af et program med samme navn. `tests/workflow_stage_b_chain_verdict.py` 377 tjek på denne gren; skyggetrinnet er kørt, taget direkte fra workflow-filen, i seks scenarier.
- Mutationssweep over hele `stage_b_shadow_report.py`: 184 mutanter, 180 fanget. De fire øvrige ændrer ingen afgørelse: en ækvivalent (placering i `sys.path`), tidsgrænsen på 120 sekunder for `gh` (to) og en afkortning af fejlteksten. Over de nye linjer i `stage_b_chain.py`: 31 af 31. Tolv håndvalgte mutationer af notitslinjen, mønstret og sammenhængsreglerne: alle fanget.

**Verificeret mod GitHub 25/12 (kun læsning)**

- Kørt mod et rigtigt døgn (24/12): 108 kørsler set, ingen med skyggejob, som ventet før trin 1, og svaret "ikke endnu". 87 sekunder for 104 læsninger.
- At et jobs id er dets check-runs id, annotationernes form, og listen pr. døgn med `created=`.

**Ikke verificeret**

- At en notits skrevet med `::notice title=...::` får den titel på check-run'et.

**Kendte svagheder**

- En gren fra før notitsen skriver ingen notits. Dens kørsler tælles som "uden udsagn" og hverken for eller imod. Et skyggejob, hvis trin fejlede før notitsen, giver heller intet udsagn.
- Optællingen bruger omkring 100 læsninger pr. døgn og tager halvandet minut pr. døgn i perioden. GitHub afkorter en filtreret liste ved 1000 kørsler; værktøjet læser derfor ét døgn ad gangen og nægter at svare, hvis et døgn når grænsen.

## 15. Autoritet fra kørselshistorikken, 31/12 (rev. 16)

### Hvorfor

Review 6562614488 gav trin 3 og 4 (#2761) NO ACCEPT med fem blokerende fund. De har én rod: en post i Actions-cachen fortalte selv, hvor den kom fra, hvornår og fra hvilket forsøg, og beslutningen troede på den. En genkørsel af det udstedende job kunne lave en frisk grøn post af gamle outputs (P2.2); "nyeste" var den senest gemte post, ikke den senest kørte kæde (P2.4); miljøet blev læst af det forkerte job (P2.3); hovedets egen cache kunne stå i stedet for en admission, der aldrig kørte (P2.1); en genbrugt PR kunne lande efter, at `main` var blevet rød (P2.5); og en indsat post med opdigtet oprindelse blev godtaget (N1).

Review 6573711101 fastholdt flytningen af autoriteten og gav første udgave af værktøjet (rev. 10) NO ACCEPT med fire fund, som har én rod: værktøjet kunne sige ja uden at have vist, at det havde set hele historikken, og at den lå stille.

Review 6574597588 lukkede P2-C og de to noter og gav rev. 11 NO ACCEPT med fire smallere fund: horisonten hvilede på en antagelse om, hvor længe et forsøg kan vare (P2-A.1); et shard-trin, der allerede havde vist rødt, kunne stå som uafsluttet (P2-B.1); `accept` holdt ikke hele svarets form, og vinduet kunne sættes bredere end aftalt (P2-D.1); og en tilstand, reglerne ikke kendte, kunne blive læst som "intet bevis" (P2-D.2).

Review 6577070441 lukkede P2-B.1 og P2-D.1, lukkede P2-A.1 for den nye læsning efter commit og gav rev. 12 NO ACCEPT på indholdet med to afgrænsede restfund: de to veje til en kørsel var ikke afstemt på alt det, en beslutning hviler på (P2-A.2), og tiderne for job og trin havde ingen samlet regel (P2-D.2a). Det bad desuden om, at linjens afgrænsning skrives ned før koblingen.

Review 6578368502 fandt de 13 felter, den symmetriske afstemning, enkeltopslaget og genlæsningen på plads og gav rev. 13 NO ACCEPT med to snævre restfund: en afsluttet kørsels sidste ændring, som er øvre grænse for dens jobs sluttider, blev ikke afstemt mellem læsevejene (P2-A.2), og tidsreglen dækkede ikke hvert tidspunkt, et job viser (P2-D.2a).

Review 6579505844 støttede det særskilte spørgejob (Q25) og gav koblingen i rev. 15 NO ACCEPT med tre fund om kvaliteten af det bevis, skyggeperioden skal levere: koden, der kørte med læsetokenet, var kandidatens arbejdsmappe og importmiljø, ikke `main`s (P2.1); et ja blev holdt op mod en kæde, hvis miljø ingen havde sammenlignet med spørgerens (P2.2); og optællingen skelnede ikke mellem den udgåede postmekanisme og kørselshistorikken (P2.3).

### Beslutning (afløser D5, D6 og mekanikken i D10)

**D15.1. Der gemmes ingen verdikt.** `scripts/stage_b_authority.py` læser hver kendsgerning i beslutningsøjeblikket. Ingen post udstedes, gemmes, slås op eller tilbagekaldes.

**D15.2. Hvilket input.** Kandidatens kædefingerprint (D2, uændret) holdes op mod fingerprintet for hver commit på `main`s linje (D15.9). Det regnes ud af commit'ens træ i git-objekterne i jobbets egen klon, med samme udvælgelse og hash som `stage_b_chain.compute`; udvælgelsen sorterer selv posterne. Git-objekter hedder efter deres indhold, så en klon kan ikke rumme et andet træ under en commits id, undtagen gennem en replace-ref eller en grafts-fil; den første slår værktøjet fra, den anden gør svaret til `incomplete`. Koblingen (trin 1 nedenfor) skal sørge for, at beslutningen træffes, før kode fra den commit, der bedømmes, har kørt i jobbet. Intet, en kørsel eller en fil siger om sit eget fingerprint, bliver troet, og `main`s input hentes aldrig hos GitHub: mangler klonen et træ, er svaret `incomplete`. (Kommandoen `fingerprint-of` kan regne det samme fingerprint ud af GitHubs træ til sammenligning; en beslutning bruger aldrig den vej.) En commit uden brugbar inputliste har intet fingerprint og er ikke samme input.

**D15.3. Hvad kørte.** For hvert forsøg af hver kørsel for en commit med samme input læses GitHubs liste over job og trin:

- **grøn:** et afsluttet første forsøg af kvalifikations-workflowet på `main`; alle ni kædejob grønne i det forsøg; admission-præfikset og admission-kæden kørt i jobbet (ikke hentet fra hovedets cache); hvert shards eget trin grønt.
- **rød:** i et hvilket som helst forsøg af en hvilken som helst kilde (D15.8), afsluttet eller ej:
  - et shard-job, der sluttede rødt eller med timeout;
  - et shards eget trin, der sluttede rødt, med timeout eller afbrudt, **eller som stadig står som kørende i et job, der er slut** (sådan efterlader GitHub et trin, når jobbet annulleres under det; set i kørsel 52540083473);
  - admission-kæden i samme tilstande, bag et grønt præfiks.
  - et admission-job, der sluttede rødt eller med timeout **uden at liste et eneste trin**. Sådan står et job, hvis runner forsvandt (set for shards i `main`-kørslerne 50130794873 og 50983464823): det kan ikke vises, at det var præfikset, der fejlede.
  Det, et trin har vist, tæller med det samme. Et job, der stadig rydder op, eller som bliver annulleret bagefter, tager det ikke tilbage.
- **åben:** et forsøg, der ikke er afsluttet og ikke viser rødt (D15.10).
- **alt andet er intet bevis.** Et rødt præfiks er produktkode, ikke kæden (som D10). Et job, der blev annulleret, før dets eget trin begyndte, har ikke målt noget.

**Job, en delvis genkørsel ikke kørte igen**, står i det nye forsøg med det nye forsøgs nummer og deres gamle tider og trin (set i kørsel 50254210477, 18/12: andet forsøg kørte ét job igen, og de andre står der med en post lavet en time efter, at de sluttede). De tæller, som de står: et rødt job er rødt i hvert forsøg, der lister det, og intet andet end et første forsøg er grønt.

At en kæde, der blev afbrudt, mens den kørte, tæller som rød, er nyt i rev. 12. Grunden: hvordan GitHub melder et job, der løber ind i sin tidsgrænse, er ikke observeret her (repositoryet har ingen kørsel med `timed_out`), og en kæde, der hænger, må ikke kunne stå som "intet bevis", mens et ældre grønt bliver ved med at træde i stedet. Valget er Anders' (Q23).

**D15.4. Hvad er nyest.** Et forsøg er et tidsrum, og tiderne er kædejobbenes egne (D15.15). Et grønt begyndte, da det første af dets ni job begyndte, og sluttede, da det sidste sluttede. Et rødt, der er slut, sluttede ved det seneste tidspunkt, noget af dets kædejob viser. Et grønt står kun, når hvert rødt sluttede tydeligt før, det grønne begyndte. Ellers:

- et rødt, der sluttede senere end det grønne, eller som ikke er sluttet, afgør: `red`;
- et rødt, der overlapper det grønne, eller som sluttede mindre end to minutter før, det grønne begyndte, lader rækkefølgen stå åben: `unsettled`;
- to grønne, der sluttede i samme sekund, kan ikke skilles: `unsettled`.

Åben rækkefølge er et nej. Det nyeste grønne skal desuden ligge på `main`, som GitHub selv sammenligner (og sammenligningens fælles forfader skal være commit'en selv), være kørt i den spørgende runners miljø (D15.6) og være højst 14 dage gammelt, regnet fra kædens afslutning (D6; grænsen kan sættes fra 1 til 30 dage).

**D15.5. Genkørsler.** En kørsel, der startes igen, kan ende et genbrug (dens røde tæller), men ikke begynde et (kun et første forsøg er grønt). Intet kan skrives, som gør gammelt bevis nyt.

**D15.6. Miljø.** Hvert af de ni job melder selv sit miljø som en notits (`stage-b-environment`). Notitserne læses af jobbets check run, som først holdes op mod jobbet: samme id, samme commit, samme navn, samme kørsel, Actions' egen app, afsluttet. Check run'et siger, hvor mange notitser der er; kommer der ikke netop så mange, er svaret ubrugeligt. Præcis én melding pr. job, alle ni ens og lig den spørgende runners; ellers intet genbrug. Den spørgende runners eget miljø tages aldrig i stedet, og en beslutning kan ikke bestilles uden et miljø.

**D15.7. Ét nej for alt, der ikke kan bruges, og én form.** Alt, der går galt, uanset hvordan, giver samme svar: `reuse: false`, `rule: unreadable` (eller `incomplete`, D15.9), exit 0. Et svar har præcis elleve felter, og dets form er skrevet ét sted (`check_verdict`): hvert felt og hvert felt i kilden og i historikken skal være der, ingen andre må være der, typerne er faste, og felterne skal sige det samme (et ja har en grøn kilde i første forsøg, fra kvalifikations-workflowet, i svarets eget miljø, ikke ældre end svarets egen aldersgrænse, og ingen åbne forsøg ved siden af). Den, der laver svaret, holder sit eget svar op mod formen, før det gives; `accept` holder det op mod den samme form, før det læses. `accept` siger `true` for et helt ja til netop dette input og dette miljø, højst ti minutter gammelt, og `false` til alt andet. Vinduet er ti minutter; en kalder kan bede om et kortere, aldrig et længere.

`accept` ser på svarets form og alder, ikke på, hvor det kommer fra. Koblingen skal give den et svar, som et betroet trin i samme job lige har lavet; et svar, der har ligget i en cache, en artefakt eller et output, andre kørsler kan skrive til, må den ikke få. Ved landing læses intet gemt svar: der spørges igen (D15.12).

**D15.8. Kilderne.** Fire workflows kalder kæden. Deres kørsler læses for commits på `main`s linje, uanset hvilken ref kørslen nævner, og hvad der startede den:

| Workflow | Kædejobbenes navn | Må et grønt træde i stedet? |
|---|---|---|
| `exact-head-qualification.yml` | `stage-b-slices / …` | Ja, ved push til `main` eller dispatch på `main` |
| `ci.yml` | `test / stage-b-slices / …` | Nej |
| `agent3-full-diagnostics.yml` | `stage-b-slices / …` | Nej |
| `build-and-release.yml` | `server-tests / stage-b-slices / …` | Nej |

Et rødt tæller fra dem alle, så længe kørslen er dette repositorys egen. Det gælder også et release-build, der nævner et tag, når tagget står på en af `main`s commits. **En kørsel for en commit, der ikke ligger på `main`s linje, er ikke bevis, hverken grønt eller rødt, uanset workflow** (en PR's hoved, en release-gren, en commit, som en merge har bragt med ind). Det er én regel for alle fire, og den afløser rev. 11's "release-builds på alle refs". Det er en afgrænsning af, hvad der tæller som bevis, ikke en påstand om, at linjen er alt, hvad `main` har peget på (D15.9, afgrænsning). En anden repositorys kørsel læses ikke. Kommer kædens job under et andet navn end kildens, er svaret ubrugeligt; det bliver aldrig sprunget over.

**En kørsel siger selv, om den kalder kæden.** GitHub oplyser for hver kørsel, hvilke genbrugelige workflows den refererer til, også når kørslen blev annulleret eller sprunget over. En kørsel for en commit med samme input, som kalder kæden fra et workflow, der ikke står i tabellen, gør svaret ulæseligt: dens job har navne, værktøjet ikke kender, så den bliver ikke gået forbi. Det samme gør en kørsel, der viser kædens job uden at sige, at den kalder kæden. Det er kørslens eget ord hos GitHub og afhænger ikke af, at nogen har husket at føre listen. Testen holder desuden listen op mod workflow-filernes tekst i denne checkout: en ny kalder gør testen rød, indtil den er nævnt her.

**D15.9. Historikken: commits, ikke et tidsrum.** Rev. 11 listede kørsler 45 dage tilbage og antog, at intet ældre kunne bære noget nyt. Den antagelse holder ikke: GitHub oplyser 30 dages genkørselsret og 35 dages løbetid, men repositoryets egne kørsler har stået i kø siden 15/9 og 7/12 uden at blive annulleret. Derfor antages intet tidsrum:

1. **`main`s linje læses af git, hel.** Første-forælder-linjen fra `main`s spids læses af git-objekterne i jobbets klon, helt tilbage til repositoryets første commit. Slutter linjen ved et sted, hvor en overfladisk klon er skåret, eller findes der en grafts-fil, er svaret `incomplete`. Linjens spids skal være den commit, GitHubs `main` peger på nu; ellers `incomplete`.
2. **De commits på linjen, der har samme input, findes dér.** Kun en commit med samme inputliste kan have samme fingerprint (listen er selv et input), så kun dem regnes der fingerprint for.
3. **Hver sådan commits kørsler listes hos GitHub efter commit'en**, uanset hvor gammel kørslen er, hvornår den kørte, og hvilken ref den nævner. Listen læses side for side og skal gå op: lige så mange kørsler, som GitHub selv tæller, ingen to gange, ingen for en anden commit, og under de 1000, en filtreret liste højst rummer.
4. **De samme kørsler listes den anden vej, og de to lister holdes til én kontrakt.** Hver kildes kørsler fra de seneste dage (aldersgrænsen plus én, regnet i hele sekunder) listes efter workflow, for tre af dem på grenen `main`, for release-builds på alle refs. Hver kørsel i begge lister bringes på én form (`RUN_FACTS`), og:
   - en liste må kun rumme det, der blev bedt om: en kørsel af et andet workflow, fra før de seneste dage eller på en anden gren gør svaret ulæseligt;
   - en kørsel, der nævner `main`, skal være for en commit på linjen;
   - **en kørsel, begge lister kan vise, skal stå i begge**, uanset hvilken af dem der mangler den. Begge kan vise en kørsel for en commit med samme input, når den er lavet inden for de seneste dage og står på den gren, workflowets liste er efter;
   - **begge lister skal sige det samme om den** i hvert af de felter, en beslutning hviler på: nummer, forsøg, tilstand, konklusion, hvad der startede den, gren, commit, hvis den er, workflow og workflowets id, om den kalder kæden, og hvornår den blev lavet og startet. **Er kørslen slut, hører tidspunktet for dens sidste ændring med**: det er øvre grænse for dens jobs sluttider (D15.15) og dermed en del af grundlaget. En kørsel, der er i gang, ændrer sig hele tiden og holdes til resten; den er under alle omstændigheder et åbent forsøg og et nej (D15.10).

   - **en kørsel, kun commit'ens liste kan vise** (lavet før de seneste dage, eller på en anden gren end den, workflowets liste er efter), kræves ikke af en liste, der ikke kan vise den. Den læses i stedet én gang til for sig selv (ét kald pr. kørsel), og dens egen post skal sige det samme efter samme regel. En gammel kørsel, der blev startet igen for et øjeblik siden, bliver set, uanset hvilket af de to svar der er bagud.

   Der er én regel for, om to svar om samme kørsel er enige (`_differ`), og den bruges alle tre steder: mellem de to lister, mellem en liste og kørslens egen post, og mellem første og sidste læsning (D15.11). Hvert svar om en kørsel holdes desuden, hvor det læses og uanset hvilken vej det kom, til formen og rækkefølgen af kørslens egne tider og til, at ingen af dem ligger efter nu.

   Intet, en beslutning hviler på, kommer altså fra ét svar alene. Er to svar uenige om noget af ovenstående, er svaret `incomplete`, uanset hvem af dem der har ret.
5. **Jobbene i hvert forsøg** læses på samme måde. En kørsel, der siger `success` i første forsøg og ikke er en, der må træde i stedet, bliver ikke åbnet: den kan ikke være grøn og er ikke rød. Det hviler på, at ingen del af kæden kan fejle uden at fælde sin kørsel (testen holder det op mod workflow-filen), og hver kørsel, der bliver åbnet, holdes op mod det: siger kørslen `success`, mens et kædejob er rødt, er svaret ulæseligt.

Én beslutning må højst bruge 400 kald. Går noget af dette ikke op, sluttes der intet af den del, der kom. En læsning koster omtrent ét kald pr. commit med samme input, ét pr. kørsel, der åbnes, og ét pr. kørsel, kun commit'ens liste kan vise; et ja læser to gange. Har `main` haft samme input i flere end omkring 120 commits (hver med sin egen kørsel på `main`), rækker budgettet ikke til et ja, og svaret er nej.

**Afgrænsning: linjen er `main`s historik, som den står nu, ikke en log over, hvor `main` har peget.** Værktøjet læser de commits, der kan nås fra `main`s spids ad første forælder. Det er ikke det samme som alt, `main`s ref har peget på:

- **En omskrivning af `main` kan værktøjet ikke se.** En commit, som en force-push har fjernet, ligger ikke på linjen, og dens kørsler læses ikke, heller ikke en rød. GitHubs aktivitetslog viser tre force-push til `main` (4/7, 9/8 og 11/9 2026; den commit, `main` stod på før den sidste, findes ikke på linjen i dag). Alle tre ligger før, kædens inputliste kom til `main` (29/12 med #2772), så ingen commit, de fjernede, kan have et af kædens fingerprints. Siden 11/9 er `main` kun flyttet ved merge.
- **Fremad er det derfor en forudsætning, at `main` kun flyttes fremad.** Bliver `main` skrevet om, efter at kæden har kørt på en commit, der forsvinder, kan et rødt forsvinde med den. Forudsætningen skal stå som regel for `main` og holdes af grenbeskyttelsen (Q24); værktøjet håndhæver den ikke. Koblingen (trin 1) kan desuden spørge GitHubs aktivitetslog (ét kald) og sige nej, hvis `main` er skrevet om eller slettet, siden inputlisten kom til; det er ikke bygget.
- **En kørsel, nogen sletter, er væk**, og dens røde med den. En ældre kørsel, som GitHub hverken tæller eller viser, kan ikke opdages.

**D15.10. Uafsluttede forsøg (Q19).** Et forsøg for samme input, der ikke er afsluttet, giver nej: `pending`. Svaret nævner det grønne, der ellers ville stå, og de åbne forsøg. Det er den forsigtige indstilling, og det er den, der er bygget, indtil Anders siger andet. Den har en målt pris: i tilbageblikket nedenfor ville 7 PR-beslutninger have fået ja; med denne indstilling får 3 af dem nej, fordi `main`s seneste push stadig kørte, og alle tre af de kørsler endte grønne. Den har også en følge: en kørsel for samme input, der aldrig starter, holder genbruget lukket, indtil nogen annullerer den, eller input ændrer sig; svaret nævner den.

Den anden indstilling er bygget og prøvet, men slået fra (`OPEN_ATTEMPTS_BLOCK`): et åbent forsøg nævnes, det afsluttede grønne står, og hvert åbent forsøg ses efter en gang til i slutningen. Den kan kun slås til med Anders' udtrykkelige accept af restrisikoen: at et forsøg, der er åbent nu, senere bliver rødt. Før det sker, skal reglen for kørsler i gang ses efter særskilt: i dag holdes en kørsel i gang ikke til sin sidste ændring, og det er forsvarligt, netop fordi et åbent forsøg er et nej. Gentjekket ved landing ser det kun, hvis det er sket inden da.

**D15.11. Intet må flytte sig imens.** Når alt andet siger ja, læses `main`s ref og alle lister en gang til, afstemt mod hinanden på samme måde (D15.9). Hver kørsel holdes op mod sig selv efter samme regel som mellem læsevejene (D15.9 punkt 4): hvert af de felter, en beslutning hviler på, og for en kørsel, der er slut, tidspunktet for dens sidste ændring. Er `main` flyttet, er en kørsel kommet til eller forsvundet, eller siger en kørsel noget andet end første gang, er svaret `unsettled`. GitHub giver ikke ét samlet øjebliksbillede; to ens læsninger er det nærmeste.

**D15.12. Svaret har en alder.** Svaret bærer tidspunktet, læsningen begyndte. Det er godt i ti minutter. Den, der lander på et genbrug, spørger igen og lander inden for det vindue (trin 3; P2.5).

**D15.13. Tilbageblik er ikke en dom.** At se, hvad historikken viste på et tidligere tidspunkt, er en anden funktion (`look_back`) med et andet skema, mærket som ikke-autoritativ og uden feltet `reuse`. Den bedømmer ikke miljø. `accept` afviser dens svar.

**D15.14. Tilstande, reglerne ikke kender, er ulæselige.** Status og konklusion for kørsler, job og trin skal være en af de værdier, GitHub oplyser; alt andet er ulæseligt. Det samme er svar, der modsiger sig selv: afsluttet uden konklusion, konklusion uden at være afsluttet, et kædejob, der siger `success`, mens dets eget trin er rødt, mangler eller står som kørende, et trin, der står to gange, et kædejob, der sluttede på en måde, reglerne ikke har et svar på (`neutral`, `stale`, `action_required`), og et job uden sin trinliste. Ét sted giver reglen efter for virkeligheden: et job, der er slut, kan stadig vise et trin som kørende (D15.3), og det er derfor ikke en modsigelse, men et afbrudt trin.

**D15.15. Tiderne: én regel for et kædejob.** Et forsøgs tidsrum (D15.4) kommer af kædejobbenes egne tider, og et job, hvis tider bryder reglen, gør svaret ulæseligt; det bliver hverken brugt eller læst som "intet bevis". Reglen gælder hvert tidspunkt, et job viser: hvornår dets post blev lavet, hvornår det begyndte og sluttede, og hvornår hvert af dets trin begyndte og sluttede. Den holdes, før noget klassificeres:

- **Plausibelt.** Ingen af tidspunkterne ligger efter nu (ud over fem minutters urforskel), og ingen af jobbets egne ligger før, dets kørsel blev lavet.
- **I tråd med tilstanden.** Et job, der venter, lister intet trin, der er begyndt. Et job, der er begyndt eller slut, eller som lister et trin, der er begyndt, har en starttid. Et trin, der er slut, har start og slut i den rækkefølge; et trin, der kører, har start og ingen slut; et trin, der venter, har ingen af delene.
- **Inden for sin kørsel.** Intet job i en kørsel, der er slut, sluttede efter kørslens sidste ændring, og posten for et job, der begyndte sit arbejde, er ikke lavet efter den.
- **I orden, for et job, der begyndte sit arbejde** (det løb til sin egen ende som grønt, rødt eller timeout, eller det lister et trin, der begyndte): det sluttede ikke, før det begyndte, og hvert tidspunkt for hvert trin, start som slut, ligger inden for jobbets egen tid. I et første forsøg er dets post lavet, før det begyndte.
- **Hvornår en post blev lavet, bruges kun til plausibilitet.** Et senere forsøg lister de job, det ikke kørte igen, med en post lavet efter, at de sluttede (D15.3); det gør ikke arbejde, der blev udført tidligere, nyt.
- En kørsel startede ikke, før den blev lavet, ændrede sig ikke sidst, før den startede, og har ikke ændret sig på et tidspunkt, der ikke har været endnu.
- Et stykke bevis sluttede ikke, før det begyndte.

Det, GitHub ses at gøre med job, der aldrig begyndte, er bevaret: et sprunget-over job og et job, der blev annulleret før sit første trin, har start og slut uden orden (set: starten fra et sekund til tolv minutter efter slutningen, og op til ti sekunder efter kørslens sidste ændring). Af sådan et job læses kun det seneste af dets tidspunkter, og dets start er aldrig et forsøgs start.

Reglen er holdt op mod 860 rigtige kørsler med 5378 job og 40629 trin, og mod hvert af jobbene, ikke kun kædens (se Efterprøvning): ingen af dem bryder den.

**D15.16. Koblingen: ét job spørger, og svaret afgør intet (skygge).** Bygget i sin egen PR oven på værktøjet. Rev. 16 efter review 6579505844.

- **De ni job melder miljø.** Hvert kædejob i `_stage_b_slices.yml` skriver én notits med titlen `stage-b-environment` lige efter checkout, dets kontrol og runnerens Python: uden betingelse og før cachen. Nøglen er `<runner-image>-py<Python-version>`. Der er intet ord at falde tilbage på for et image, ingen kender, og Python kører isoleret (`-I`), så intet i checkouten træder i stedet for det modul, der spørges.
- **Spørgsmålet stilles af et job for sig selv,** `stage-b-authority` i `exact-head-qualification.yml`, og ikke af admission-jobbet, som rev. 10 til 14 skrev (Q25; reviewet støtter det). Tilladelsen til at læse kørsler og checks findes så kun i job, der ikke kører kandidatens tests: `_stage_b_slices.yml`, `_tests.yml` og release-workflowet får ingen nye rettigheder.
- **Kandidaten er data, aldrig kode (P2.1).** Spørgejobbet og skyggejobbet har ingen checkout. Et trin uden token laver en tom mappe med sit eget git-repository, henter `main`s historik som commits og træer og skriver værktøjet og det, det importerer (tre filer), ud af `main`s git-objekter. Hver fil skal være en almindelig fil i `main`s træ, og dens bytes skal hashe til det id, træet nævner; ellers gives mappen ikke videre. Dér, hvor koden bruges, holdes den én gang til op mod `main`: tre almindelige filer, intet ved siden af, hver med de bytes, `main`s spids har. Python kører isoleret (`-I -B`), så hverken arbejdsmappen eller miljøet lægger et modul til. Den commit, der spørges om, hentes som git-objekter ind i samme repository og skal være netop den commit; ingen af dens filer skrives ud. Har `main` ikke koden endnu (den PR, der bringer den), bliver der ikke spurgt.
  - Det afløser rev. 15's sammenligning af seks filer mellem kandidat og `main`. Når det er `main`s kode, der kører, og kandidaten kun er data, er den sammenligning hverken en grænse eller nødvendig: en kandidat, der har ændret maskineriet, får svaret fra `main`s kode, og det er et andet input, altså et nej.
- **Tilladelser og token (P2.1).** `actions: read` og `checks: read` er jobrettigheder i de to job og ingen andre steder. Tokenet gives til ét trin i hvert job: spørgetrinnet og rapporttrinnet. Ingen action gemmer det (der er ingen checkout), og `setup-python` får intet. Det er en afgrænsning af, hvor tokenet bruges. Det er ikke en tillidsgrænse over for en PR, der ændrer workflow-filen (se nedenfor).
- **Spørg og tag imod i samme proces.** `ask` kalder `decide` og giver svaret til `accept`, uden at svaret forlader processen. Det input, `accept` binder svaret til, er spørgerens egen udregning og ikke svarets ord for det, og uret læses igen efter beslutningen. Ud kommer ét af tre ord: `reusable` (et helt, frisk ja for netop dette input og dette miljø), `not-reusable` med nejets regel, eller `unreadable` (ikke en verdikt, eller et ja, `accept` ikke tager). Det fjerde ord, `none`, er koblingens eget: der blev ikke spurgt. Med ordet følger det miljø, spørgeren nævnte, når det er et identificeret miljø.
- **Et identificeret miljø (P2.2).** En nøgle nævner et miljø, når den har et runner-image og en hel Python-version (`known_environment`). `unknown-py3.12.1` og `-py3.12.1` er almindelige nøgler og nævner intet miljø. Det gælder spørgerens nøgle (en beslutning for en sådan nøgle afvises, før noget læses) og hvert jobs melding (ni job, der alle melder et image, ingen kender, har ikke meldt ét miljø: to, der ikke kunne sige, hvor de kørte, kørte ikke samme sted).
- **Skyggen sammenligner samme miljø (P2.2).** Et ja holdes op mod den kæde, der kørte ved siden af. Skyggejobbet læser derfor, hvor den kædes ni job selv siger, de kørte (samme læsning som for en kilde, D15.6: én notits fra hvert jobs check run, bundet til jobbet), og holder det op mod det miljø, spørgsmålet blev stillet for. Resultatet er `same`, `differs` eller `unknown` (en af dem mangler, er ulæselig eller er ikke et identificeret miljø).
  - **En grøn kæde er kun enig med et ja (`agree`), når miljøet er det samme.** Ellers er kørslen `not-comparable` og tæller ikke som bevis.
  - **En rød kæde ved siden af et ja er en uenighed (`disagree`), uanset hvad der vides om miljøet.** Det er et bevidst valg. Uenigheden er det, skyggen er til for at finde, og den må ikke falde bort, fordi en læsning hos GitHub fejlede eller en melding manglede. Det, der vides om miljøet, står ved uenigheden som en del af dens forklaring.
  - Blev der ikke spurgt, er der intet at sammenligne, og den ene linje, der siger det, skrives af trinnet selv uden kode.
- **Hver mekanisme tælles for sig (P2.3).** En notits siger selv, hvilken mekanisme den kommer fra: kørselshistorikkens nævner sig (`authority=run-history`) og sit miljøbevis; en linje uden navn er postmekanismens. De to læses aldrig som hinanden. `scripts/stage_b_shadow_report.py` tæller dem hver for sig (skema v2), og kun kørselshistorikkens udsagn tæller mod kriteriet: postmekanismens enigheder er bevis for en mekanisme, der er væk, og står på deres egen linje. En uenighed fra en af dem stopper kriteriet, til den er forklaret, og står med sit ophav: en rød kæde på et input, en grøn skulle stå i stedet for, angår det, begge mekanismer hviler på. Advarslen ved en uenighed siger også, hvis den er.
- **Samme betingelse, samme miljø.** Spørgejobbet kører under kædens betingelse, ord for ord, og på samme runner-image og Python som kædejobbene, så det miljø, det spørger for, er det, kæden skal køre i. Om kæden så kørte dér, er det, skyggen holder op (punktet ovenfor).
- **Intet udstedes, gemmes eller slås op.** Trinene, der gjorde det, er taget ud af workflowet. Koden for posten (`verdict-create`, `verdict-verify` og `shadow` i `scripts/stage_b_chain.py`) kaldes ikke længere af noget workflow og tages ud for sig (Q26).
- **Afgør intet.** Hverken kæden eller `stage-b-verdict` venter på spørgejobbet eller læser dets svar. Hvert trin i de to job har `continue-on-error` og sin egen tidsgrænse, og spørgsmålet og rapporten har hver deres egen grænse under trinnets, så et spørgsmål, der hænger, bliver til et svar, der ikke kom (`unreadable`), og ikke til et trin, der intet sagde. Hele kørslens afslutning kan vente på skyggejobbet (højst 20 minutter); det er ikke en afhængighed for dommen.

Det, koblingen ikke er:

- **Den er ikke det, der giver lov.** I en PR-kørsel er workflow-filen kandidatens egen. Jobbet kører `main`s kode på kandidaten som data, men en PR, der ændrer workflow-filen, kan ændre, hvad jobbet gør. Derfor kræver et genbrug (næste trin) også landingsværktøjets egen friske forespørgsel (P2.5).
- **Et push til `main` får altid nej.** Kørslen selv er et åbent forsøg for sit eget input (Q19), så et push kører altid kæden, og det er de kørsler, der er bevis.
- **Historikken er hel, også ved et push.** Jobbet laver sit eget repository og henter `main` uden dybdegrænse, så intet er skåret af, heller ikke når den commit, der spørges om, er `main`s spids. (Rev. 15 fetchede oven på en checkout med dybde 1; ved et push var `main`s linje så skåret af ved spidsen. Det gav `incomplete`, altså et nej og ikke et forkert ja.) Hvert job begynder i en ny mappe, så en ref fra en tidligere, fejlet hentning kan ikke blive liggende.
- **Hentningen er anonym.** Repositoryet er offentligt, og trinnet, der henter, har intet token. Bliver repositoryet privat, fejler hentningen, og der bliver ikke spurgt, indtil trinnet får en måde at hente på.
- **Prisen** er to korte job pr. kørsel (4 til 15 sekunder hver i prøven) og 7 til omkring 50 kald til GitHub pr. spørgsmål (loftet er 400), plus 19 kald, når et ja skal holdes op mod kædens miljø.
- **Q24 er ikke bygget:** jobbet spørger ikke aktivitetsloggen.

### Sådan lukker det fundene

| Fund (6578368502) | Lukning | Test |
|---|---|---|
| P2-A.2 (rest), sidste ændring | D15.9 punkt 4 og D15.11: én regel for to svar om samme kørsel (`_differ`), brugt mellem listerne, mod kørslens egen post og ved genlæsningen; en afsluttet kørsels sidste ændring hører med. Hvert svar holdes til form og plausibilitet, hvor det læses (`_run`) | en anden sidste ændring i den ene liste, i den anden og i kørslens egen post (3); en kørsel i gang med en anden sidste ændring er ikke en uenighed; et svar med en sidste ændring, der ikke har været endnu, eller tider i forkert orden, i hver af de tre veje (4); en kørsel, der er væk ved genlæsningen; reglen for sig: hvert af de 13 felter, sidste ændring for afsluttede, ikke for kørsler i gang |
| P2-D.2a (rest), hvert tidspunkt | D15.15: reglen dækker postens tidspunkt, jobbets start og slut og hvert trins start og slut, før noget klassificeres | 46 observationer, der modsiger sig selv, hver ulæselig (42 af job og trin, 3 af kørsler, 1 af bevis); nye blandt dem: en post lavet i fremtiden, før kørslen eller efter kørslens sidste ændring; et job, der venter og lister et begyndt trin (med og uden starttid); et trin, der begyndte efter, eller sluttede før, sit jobs egen tid, også et trin, der stadig står som kørende; det observerede bevaret: sprungne-over job med post og start efter kørslens sidste ændring, et ventende job uden start, en delvis genkørsel |
| Note: Q24 er en forudsætning, ikke opfyldt | Betingelserne for aktivering står under trin 2 nedenfor | |
| Note: reglen for kørsler i gang, hvis den anden Q19-indstilling skal bruges | D15.10 | |

| Fund (6577070441) | Lukning | Test |
|---|---|---|
| P2-A.2, de to læseveje | D15.9 punkt 4 og D15.11: én form for en kørsel, én kontrakt for begge lister (kun det, der blev bedt om; i begge, begge veje; ens i hvert af 13 felter), en kørsel, kun den ene liste kan vise, læst for sig selv, og samme felter plus sidste ændring ved genlæsningen. D15.8: en kørsel siger selv, om den kalder kæden | hvert felt sagt anderledes i den ene liste (12 tilfælde); kørslen mangler i den ene eller den anden liste (5); en kørsel uden for det, listen blev bedt om (3); en kørsel, der siger noget andet om sig selv, end commit'ens liste gør (6), og dens svar erstattet af 11 ting, der ikke er en kørsel; en ukendt kalder; en kørsel, der viser kædens job uden at kalde kæden; en kørsel startet igen og en kørsel lavet mellem de to lister; hvert af de 13 felter og sidste ændring ved genlæsningen; GitHubs egne to lister for `main`-commit d28ac93b, og de samme med en ændring, et hul og et hul den anden vej; loft og budget står |
| P2-D.2a, tidslinjen | D15.15: én regel for et kædejobs tider; D15.4: et rødt slutter ved det seneste tidspunkt, dets job viser; D15.3: et admission-job, der sluttede rødt uden trin, er rødt | 32 tider, der modsiger sig selv, hver ulæselig (job, trin, kørsel og bevis); det observerede bevaret: sprungne-over job med start 1 s, 11 s og 12 minutter efter slut, et job annulleret før sit første trin, en delvis genkørsel; GitHubs egne svar for et shard, der fejlede uden trin (kørsel 50983464823), og for begge forsøg af en delvis genkørsel (50254210477) |
| Note til P2-A.1: linjen er ikke en log over ref-opdateringer | D15.9, afgrænsning; Q24 | (dokumentation; aktivitetsloggen er læst, se Efterprøvning) |
| Note: Q20 må ikke fremstå som hel ref-historik | D15.8 og D15.9 siger "`main`s linje, som den står nu" | |

| Fund (6574597588) | Lukning | Test |
|---|---|---|
| P2-A.1, horisonten | D15.9: ingen tidshorisont. `main`s linje læses hel af git; hver commit med samme input får sine kørsler listet efter commit, uanset alder | en kørsel fra 200 dage siden startet igen i dag; en kørsel, der ventede 150 dage og kørte i dag; en kørsel uden job i 24 dage; en klon skåret af; en grafts-fil; GitHubs `main` et andet sted end klonens; en kørsel, der siger `main`, for en commit uden for linjen; de to veje uenige; budgettet |
| P2-B.1, trin og job | D15.3: et trin, der har vist rødt eller blev afbrudt, tæller med det samme, også mens jobbet rydder op, og også når jobbet annulleres bagefter | ti forløb for et shard og dets job og fire for admission; GitHubs egne svar for et rødt shard, en annulleret kørsel, et job med et trin, der stadig står som kørende, og et job i gang |
| P2-D.1, `accept` | D15.7: én form, holdt af den, der laver svaret, og af den, der læser det; vinduet er fast | hvert af de elleve felter og hvert felt i kilde og historik fjernet, tilføjet eller af forkert type, i ti slags svar (1084 ændrede svar, og 159 ændringer i et ja's kilde og historik); 37 svar, der modsiger sig selv; vinduer over ti minutter og vinduer uden tid afvist, også på kommandolinjen |
| P2-D.2, API-tilstande | D15.14 | 24 tilstande, reglerne ikke kender; ukendte ord for status og konklusion i kørsler, job og trin; en kørsel, der siger `success` med et rødt kædejob |

| Fund (6573711101) | Status |
|---|---|
| P2-A, historikkens omfang | Kilderne og sidelæsningen står (D15.8); horisonten er afløst af D15.9 |
| P2-B, tidsorden og samtidighed | Står (D15.4, D15.11); åbne forsøg er nu et nej (D15.10) |
| P2-C, miljø og tilbageblik | Lukket af review 6574597588 (D15.6, D15.13) |
| P2-D, ét nej | Står; formen er strammet (D15.7, D15.14) |

| Fund (6562614488) | Lukning |
|---|---|
| P2.2 | Der udstedes intet. Kun første forsøg er grønt, og dets tid er kædens |
| P2.4 | Rækkefølgen er kædejobbenes egne tider hos GitHub. En rød kørsel kræver ingen post for at tælle |
| N1 | Ingen post at forfalske. At en kørsel siger `main`, er ikke nok: commit'en skal ligge på `main` |
| P2.3 | Miljøet meldes af de ni job selv (kræver koblingen nedenfor) |
| P2.1 | En kørsel, hvis admission kom fra en cache, er intet bevis. Resten (gate 1 og den dispatchede release-kørsel) kræver koblingen nedenfor |
| P2.5 | Samme spørgsmål stilles igen ved landing, og svaret har en alder (kræver koblingen nedenfor) |

### Hvad der er bygget i denne PR, og hvad der ikke er

**Bygget:** værktøjet, dets test og en optagelse af GitHubs egne svar (en grøn kørsel, et rødt shard, en annulleret kørsel, et shard, der fejlede uden trin, et job med et trin, der stadig står som kørende, et job i gang med sin kørsels post, begge forsøg af en delvis genkørsel, kørslerne for én af `main`s commits listet begge veje, et jobs check run og notitser, `main`s ref). Værktøjet står på kædens egen inputliste, så en ændring af det er en ændring af input. Intet workflow på `main` bruger det.

**Ikke bygget endnu (næste PR'er, i denne rækkefølge):**

1. **Bygget (D15.16, rev. 15 og 16), med to ændringer:** det er et job for sig selv, der spørger, ikke admission-jobbet, og det kører `main`s kode på kandidaten som data i stedet for kandidatens egen. ~~De ni job melder miljø; admission-jobbet henter `main`s hele historik som git-objekter (commits og træer, ingen filindhold), spørger værktøjet, før kode fra den bedømte commit har kørt, og melder svaret; skyggejobbet sammenligner svaret med kørslens udfald. Udstedelse, lagring og opslag af poster tages ud. Workflowet skal kunne læse Actions og checks (`actions: read`, `checks: read`).~~ Ikke bygget: at jobbet også spørger GitHubs aktivitetslog (Q24). Afgør stadig intet.
2. Genbrug bag kontakten (afløser #2761), kun gennem `accept` på et svar fra samme job, med landingsværktøjets egen friske forespørgsel inden for vinduet (P2.5), gate 1's krav om, at admission kørte i den dømte kørsel, og frisk admission for den dispatchede release-kørsel (P2.1). **Før genbrug slås til** (review 6578368502): reglen for `main` fremover og grenbeskyttelsen er verificeret; aktivitetsloggen læses hel og giver nej, når historikken mangler eller er usikker; risikoen ved slettede kørsler har en ejer; og skygge og kobling holdes adskilt fra det, der giver lov.
3. Release-buildet (afløser #2763).

### Efterprøvning

**Verificeret mod GitHub, 31/12:**

- **To rigtige beslutninger** med denne sessions token, fra en klon med `main`s hele historik (2114 commits på linjen). For det input, `main` havde indtil kl. 20:47 (kl. 21:22): 7 commits med samme input, 21 kørsler, de to lister enige om hver kørsel, 7 forsøg åbnet og de syv grønne kæders tider inden for reglen, 14 kørsler sprunget over. Svaret var `environment`: den nyeste grønne (kørsel 52988607279) meldte intet miljø. 22 kald. For `main`s nye spids (kl. 21:20): `none`, med `main`s egen kørsel, der stadig var i gang, nævnt som åbent forsøg; 7 kald. Et ja for det første input ville koste omkring 50 kald: de 22, otte check runs mere med notitser (16) og den anden læsning (12). Det tal er udledt, ikke målt.
- **Reglerne for form og tid holdt op mod alt, der kunne hentes** (hentet 31/12 kl. 18:54 til 19:08; holdt op mod reglen i rev. 14 kl. 21:17): 860 kørsler af de fire workflows (alle, der ikke sluttede grønt eller blev startet igen, og de 60 nyeste grønne) med 5378 job og 40629 trin. Hver kørsel, hvert job og hvert trin passerer grænsen, og **intet job, kædens eller andre, bryder tidsreglen (D15.15)**. Det, der blev set, og som reglen er skrevet efter:
  - sprungne-over job: 855 af 1538 har start efter slut (op til 743 sekunder); ingen af dem har trin;
  - annullerede job: 26 af 680 har start ét sekund efter slut, alle uden trin; ingen annulleret job med trin har det;
  - job, der løb til sin egen ende (2728 grønne, 429 røde): ingen sluttede, før de begyndte; ingen begyndte, før kørslen blev lavet; ingen sluttede efter en afsluttet kørsels sidste ændring; hvert trin ligger inden for sit job;
  - 76 job i senere forsøg er kopier fra et tidligere (post lavet efter, at jobbet sluttede); ingen i et første forsøg;
  - ingen jobpost er lavet før sin kørsel (5378 af 5378), og intet job sluttede før den; 286 sprungne-over job har post og start op til ti sekunder efter kørslens sidste ændring, ingen job, der begyndte, har det;
  - hvert af de 81254 trin-tidspunkter, start som slut, ligger inden for sit jobs egen tid;
  - ingen job i udsnittet ventede (alle var i gang eller slut), så reglen for ventende job er ikke set mod rigtige data;
  - 5 shards i fire kørsler fejlede uden at liste et trin (to af dem på `main`: 17/12 og 22/12);
  - de eneste afvisninger er de kendte: admission-job fra før 29/12, hvis trin hed noget andet.
- **GitHub siger selv, hvilke kørsler der kalder kæden:** i alle 860 kørsler og i kørslerne for 45 commits spredt over hele `main`s linje står feltet der altid, og kun de kendte workflows kalder kæden.
- **GitHubs aktivitetslog for `main`:** tre force-push (4/7, 9/8, 11/9 2026), ingen sletning; alle før inputlisten kom til `main` den 29/12.
- **`main`s hele historik som git-objekter**, uden filindhold: 5607 commits, 6 til 8 MB, et til to sekunder at hente her.
- **GitHubs grænser holder ikke som antagelse:** kørsler står som `queued` uden job siden 15/9 (blandt andre 34952510817) og 7/12 (47899496892 på `main`), langt ud over de 35 dage, GitHub oplyser.
- **Et job, der er slut, kan vise et trin som kørende:** job `exact-head-core` i kørsel 52540083473 (29/12) er `cancelled`, og trinnet, det blev annulleret under, står stadig som `in_progress`. Optagelsen ligger i testen.
- **Et rødt shard og en annulleret kørsel**, som GitHub lister dem (kørsel 44305462572 og 43186954411), ligger i testen og læses som rødt.
- **Tilbageblik over alle fulde Stage B-kørsler siden 27/12** (miljøet ikke bedømt), med reglerne i rev. 14: 25 kunne sammenlignes, 14 af dem PR-beslutninger. Med åbne forsøg som nej (D15.10): **4 PR'er ville have fået ja, og alle 4 endte grønne; 0 uenige**; 3 nej, fordi en kørsel på `main` stadig var i gang; 7 nej, fordi `main` ikke havde en færdig kørsel for det input. Med den anden indstilling: 7 ja, alle 7 grønne, 0 uenige. Reglerne gav ingen nye afvisninger: de 19 kørsler, der ikke kan læses, er dem fra før 29/12 med de gamle trin-navne.
- **De tre veje til en kørsel er enige, også om sidste ændring** (kl. 21:18): for de 21 afsluttede kørsler på de 7 commits sagde listen efter commit, listen efter workflow og kørslens egen post det samme i alle 13 felter og om tidspunktet for sidste ændring, og en læsning 15 sekunder senere sagde det samme. For `main`s nye spids det samme for dens 3 kørsler (2 afsluttede, 1 i gang).
- **GitHub har stadig job og trin for gamle kørsler:** kørsler fra 16/11 lister 10 job med trin, og røde kørsler fra 17/11 og 18/11 viser stadig, hvilket shard der var rødt.
- **Release-kørsler** hedder det, D15.8 siger, og bliver startet igen: to af de fem seneste er i andet forsøg.

**Prøvet i Actions med workflowets eget token:** kørsel 53034636509 på grenen `probe/stage-b-authority-contract` (commit `adb67bdf317aa210a9295737ac9c7e20501e7571`, med samme værktøjsfil som denne PR: blob `753e75307e8604123d87c4883db2123ad04f04ad`). Grenen er ikke en PR og skal ikke landes. Jobbet var tjekket ud, som et job bliver det (kun sin egen commit, klonen skåret dér), og hentede så `main`s hele historik uden filindhold. Med `contents: read`, `actions: read` og `checks: read`:

- **Historikken:** 2,0 sekunder, 21 MB på disken, 5638 commits, 2114 af dem på `main`s linje, tilbage til repositoryets første commit. Linjens spids var den commit, GitHub sagde, `main` stod på.
- **Notitsen:** jobbets egen notits kom tilbage bundet til jobbets check run: netop én (`ubuntu26-py3.14.4`), ved siden af en anden annotation, uden ventetid.
- **En beslutning for prøvens egen commit** (input, `main` aldrig har haft): `none`, 5 kald, 8 sekunder.
- **En beslutning for `main`s spids** (nyt input siden kl. 20:47): `none`, med `main`s egen kørsel i gang nævnt som åbent forsøg; 7 kald, 9 sekunder.
- **En beslutning for det input, `main` havde før:** `environment` efter at 7 forsøg, sammenligningen med `main`, et check run og dets notitser var læst for den grønne kørsel 52988607279; 22 kald, 20 sekunder. Det samme med den anden indstilling for åbne forsøg.
- **De tre veje til en kørsel:** for begge input var listen efter commit og listen efter workflow enige om hver kørsel (21 og 3), i alle 13 felter og, for de afsluttede (21 og 2), om sidste ændring; hver kørsel læst for sig selv sagde det samme efter samme regel; og en læsning ti sekunder senere sagde det samme.
- **Tidsreglen:** alle 72 kædejob i de 24 kørsler holder den (63 afsluttede og 9 i en kørsel i gang).
- `accept` afviste alle fire svar. Intet træ og ingen blob blev hentet hos GitHub.
- **Tokenets ramme** var 5000 kald i timen. Prøven brugte 174.
- Et trin, der kører i et job, der kører, står som `in_progress` med start og uden slut (jobbets eget trin, læst imens).

**Verificeret lokalt:** `tests/workflow_stage_b_authority.py`, 478 tjek, mod et rigtigt git-repository, testen selv laver (en `main`-linje med en merge, commits med og uden samme input, grene ved siden af, kloner skåret af, med grafts og uden et træ). 262 håndlavede mutationer af værktøjet og af den fælles udvælgelse; alle fanges. Første gennemløb i denne runde fangede 261; den ene overlever (en kørsel i gang som grænse for, hvornår en post blev lavet) blev fanget af en anden regel i de samme tests og har nu sin egen. De to eksisterende kædetests består (129 og 400), og repositoryets gates er grønne. Hele suiten på 195 workflow-tests er kørt på grenen med `main` flettet ind: 189 grønne; de 6 røde er de samme, der er røde på urørt `main` i dette miljø.

**Ikke verificeret:**

- **Et ja er aldrig givet mod rigtige data.** De ni kædejob melder ikke miljø endnu, så hver rigtig beslutning ender i `environment` eller tidligere. Vejen til et ja, og dermed genlæsningen inde i en beslutning, er kun gået i testen; de rigtige læsninger ovenfor er lavet uden for en beslutning.
- **Et job, der venter, er ikke set med sine felter** (udsnittet havde ingen). Reglen for det er sat af, hvad tilstanden betyder.
- **Hvordan GitHub melder et job, der løber ind i sin tidsgrænse.** Repositoryet har ingen sådan kørsel. Reglen tager begge muligheder: `timed_out` er rødt, og et trin, der blev afbrudt, er rødt.
- **At `main` ikke bliver skrevet om fremover** (D15.9, afgrænsning). Værktøjet ser det ikke, og grenbeskyttelsen kan ikke læses med denne sessions token.
- **En kørsel, nogen sletter, er væk.** Dens røde tæller ikke mere. Det kræver skriveadgang til repositoryet.
- **At listen efter commit er hel**, ud over at den går op med GitHubs eget tal og er afstemt med listen efter workflow for de seneste dage. En ældre kørsel, som GitHub hverken tæller eller viser, kan ikke opdages.
- **Et admission-job, der fejler uden trin, er ikke set.** Det er set for shards (fem gange). Reglen for admission er sat efter dem.
- **GitHub gemmer ikke trin for evigt:** kørsler fra juli og august lister job uden trin. Et grønt kædejob uden trin er ulæseligt, så en commit, hvis input `main` har haft længere, end GitHub gemmer trin, får intet genbrug. Hvor længe det er, er ikke målt; det er et nej, ikke et forkert ja.
- Kædejobbenes navn i `ci.yml` og `agent3-full-diagnostics.yml` er udledt af workflow-filerne. Navnet i `build-and-release.yml` er læst af rigtige kørsler.
- Koblingen: intet af dette afgør noget endnu. (Koblingen er bygget som skygge, se D15.16 og efterprøvningen nedenfor; den afgør stadig intet.)

### Koblingen: sådan lukker rev. 16 fundene (review 6579505844)

| Fund | Lukning | Prøvet med |
|---|---|---|
| P2.1, koden der faktisk kører | D15.16: ingen checkout; `main`s kode ud af `main`s git-objekter til en tom mappe, holdt op mod `main`s træ, da den blev taget, og igen, hvor den bruges; Python isoleret; kandidaten hentet som git-objekter; tokenet til ét trin i hvert job, intet til `setup-python` | Trinene kørt, taget fra workflow-filen, mod en lokal server, hvis `main` har det rigtige værktøj som committede filer: en kandidat, hvis eget værktøj og moduler ved siden af er noget andet, på en runner, hvis arbejdsmappe og Python-sti rummer mere af det samme (ingen linje af det kørte); en `main`, hvor en kodefil er et link, en mappe eller væk; bytes, der ikke hasher til træets id; en fil ændret, et modul lagt ved siden af, en fil erstattet af et link (også til en fil med de rigtige bytes), efter at koden blev taget; en commit, der ikke findes, og et navn i stedet for en commit |
| P2.1, skyggetrinnet uden kontrol af checkout | Skyggejobbet har ingen checkout mere. Rapporten laves af `main`s kode, holdt op mod `main` før brug; er koden der ikke, laves ingen rapport | Samme prøver for skyggetrinnet |
| P2.2, samme miljø | D15.16: skyggen læser den aktuelle kædes ni meldinger og holder dem op mod spørgerens miljø; `agree` kræver samme, identificerede miljø | Ens miljø, andet miljø, ét job et andet sted, ét job uden melding, ingen meldinger, et image ingen kender, intet miljø fra spørgeren, GitHub nede; i Actions: `agree … environment=same` og `not-comparable … environment=differs` mod prøvens egne ni job |
| P2.2, `unknown` som miljø | Intet ord at falde tilbage på; `known_environment` kræver image og hel Python-version | 5 nøgler, der er miljøer, 15, der ikke er; en beslutning for en sådan nøgle afvist, før noget læses |
| P2.3, to mekanismer i én optælling | Notitsen nævner sin mekanisme; rapporten tæller hver for sig; kun kørselshistorikken tæller mod kriteriet | 35 gamle enigheder alene: ikke opfyldt; 29 nye over to dage og 40 gamle over otte: ikke opfyldt, hverken på antal eller dage; 30 nye og 5 gamle: opfyldt, de gamle nævnt og ikke talt; en gammel uenighed blandt 40 nye enigheder: stopper, og står som postmekanismens |
| Note: `shadow` og falske ikke-tekstværdier | Kun tom tekst er "intet sagt"; alt andet, der ikke er et af ordene, er `unreadable` | `None`, `0`, `False`, `[]` som ord og som regel |
| Note: hel historik ved checkout med dybde 1 | Ingen checkout; eget repository og hentning uden dybdegrænse (se "Det, koblingen ikke er") | Et push (den commit, der spørges om, er `main`s spids): hele linjen på tre commits ses |
| Note: røde enkeltchecks, runner-tab | Ikke lukket; står under "Ikke verificeret" | |

### Koblingen: efterprøvning (rev. 16)

**Prøvet i Actions med workflowets eget token:** kørsel 53059644660 på grenen `probe/stage-b-authority-contract` (commit `f20dad63ff6a9e589fa6eab029b2cf4d65bddb97`, med denne PR's værktøjsfil: blob `9d66cb40470a3ca056706b53909dc1c955dc1f4f`). En kørsel 29 minutter før (53056427846, på værktøjet før den sidste lille ændring efter mutationsprøven) gav de samme svar. Prøvens workflow er lavet af de rigtige filer: spørgejobbet og skyggejobbet er taget, som de står i `exact-head-qualification.yml` (trinnet, der tager koden: 26 linjer; spørgetrinnet: 47; skyggetrinnet: 54), og de ni job bærer kædens eget meldetrin. Prøven tjekker selv, at det er sådan, linje for linje. I fem af prøvens job er én linje ændret: koden tages fra prøvegrenen i stedet for `main`, fordi `main` ikke har værktøjet endnu. Grenen er ikke en PR og skal ikke landes.

- **Ingen checkout, intet token til `setup-python`, koden taget ud af git:** i alle seks job af de to slags var der intet checkout-trin, `setup-python` satte Python op uden token, og trinnet, der tager koden, lykkedes med en anonym hentning.
- **De ni job:** `chain_environment` fandt denne kørsels ni job på deres navne og læste én notits fra hvert jobs check run: ét identificeret miljø, `ubuntu26-py3.12.16`, uden ventetid. Et job på samme image og Python lavede selv samme nøgle.
- **Spørgejobbet, som det står:** `main` har ikke værktøjet, så koden blev ikke taget, og der blev ikke spurgt (`none`). Jobbet tog 3 sekunder.
- **Det samme job med koden taget fra prøvegrenen:** spurgt, og svaret kom som jobbets outputs: `not-reusable`, `incomplete`, og spørgerens miljø `ubuntu26-py3.12.16`. (Grenens linje er ikke `main`s, så svaret er `incomplete`.) 7 sekunder.
- **Skyggejobbet, fortalt at svaret var et ja for spørgerens miljø:** det læste denne kørsels ni meldinger og skrev `agree lookup=reusable rule=- actual=success authority=run-history environment=same`. Fortalt at spørgsmålet var stillet for `ubuntu24-py3.12.3`: `not-comparable … environment=differs`. 13 og 10 sekunder.
- **De øvrige skyggejob:** `would-miss lookup=none … environment=-` (linjen skrevet uden kode, og den er den linje, værktøjet selv skriver for det), `would-miss lookup=not-reusable rule=incomplete …` og `would-miss lookup=not-reusable rule=environment …`. Hver notits blev læst tilbage som et udsagn fra kørselshistorikken og ikke som postmekanismens. Ingen advarsel.
- **Værktøjets eget `ask` for `main`s spids** (`9f3ff19f9bb685a3d73135ded7246129483e8990`): `not-reusable` med reglen `environment`, som i rev. 15.
- **Den forrige prøve** (værktøjets kontrakt) kørte igen på samme commit med den nye værktøjsfil og bestod (kørsel 53059644694).

**Verificeret lokalt:**

- `tests/workflow_stage_b_authority.py`, 710 tjek (rev. 15: 619). Nyt: et identificeret miljø; `chain_environment` (ét miljø, og 15 måder, det ikke er kendt på); `shadow` med de to miljøer i 60 kombinationer, og 18 par af ord, der ikke hænger sammen.
- `tests/workflow_stage_b_chain_verdict.py`, 518 tjek (rev. 15: 438). De to jobs trin er kørt, taget direkte fra workflow-filen, uden arbejdstræ og mod en lokal server; se tabellen ovenfor. Et program i stedet for `gh` svarer for GitHub.
- `tests/workflow_stage_b_shadow_report.py`, 131 tjek (rev. 15: 112). Nyt: de to mekanismer talt hver for sig, blandede perioder, og hvorfor et ja ikke kunne sammenlignes.
- **139 håndlavede mutationer** (44 i værktøjet, 9 i notitsens læser og skriver, 12 i optællingen, 63 i `exact-head-qualification.yml`, 11 i `_stage_b_slices.yml`). 137 blev fanget i første gennemløb. De to overlevere sad i samme linje i `chain_environment`: den ene (et kædejob listet to gange) fik en test og fanges nu; den anden viste en betingelse, jobbets check run allerede holder, og den er fjernet.
- De øvrige kædetests består (fingerprint 129), og repositoryets gates er grønne. Hele suiten på 195 workflow-tests er kørt på grenens endelige træ: 189 grønne; de 6 røde er de samme, der er røde på urørt `main` i dette miljø.

**Ikke verificeret:**

- **Spørgejobbet har ikke kørt i `exact-head-qualification.yml` selv.** En kladde kører ikke Stage B, og indtil landing har `main` ikke koden, så også togets egen kørsel vil sige `none`. Det første rigtige spørgsmål i workflowet kommer med den første PR efter landing.
- **Et ja gennem workflowet er ikke set.** Det kræver en grøn kørsel på `main`, hvor de ni job har meldt miljø, altså en kørsel efter landing. Vejen er gået i testen med et fast ur, og skyggens del af den (`agree … same`) er set i Actions, fortalt et ja.
- **At en PR, der ændrer workflow-filen, ikke kan få jobbet til at gøre noget andet,** kan koblingen ikke sikre. Det er skrevet ned som afgrænsning, og det er grunden til landingsværktøjets egen forespørgsel i næste trin.
- **Et spørgejob eller skyggejob, hvis runner forsvinder,** gør ikke kørslen rød, men dets eget check bliver rødt. Hvad landingsværktøjet gør ved det, er ikke prøvet. Det samme gælder en servicefejl hos GitHub midt i et trin.
- **Samme nøgle i alle ni job er set i fire prøvekørsler,** ikke vist som regel. Giver GitHub to job i samme kørsel forskellig Python, er svaret `environment` for en kilde og `not-comparable` i skyggen: aldrig et forkert ja.
- **Spørgsmålets og rapportens egne tidsgrænser** (7 og 4 minutter) er ikke set udløst.
- **Den anonyme hentning** er set virke i én prøvekørsel (seks job). Om GitHub nogensinde begrænser den for runnere, er ikke kendt; sker det, bliver der ikke spurgt.
- **Merge group-kørsler** er kun regnet ud af betingelsen; repositoryet har ingen merge queue.

### Nye valg til Anders

| Nr. | Spørgsmål | Anbefaling |
|---|---|---|
| Q14 | Skal en rød kørsel på `main` i ét miljø ende genbruget i alle miljøer? | Ja (det er sådan, værktøjet gør) |
| Q15 | Må kun første forsøg være grønt bevis? | Ja |
| Q16 | Må kvalifikations-workflowet få læseadgang til Actions og checks? | Ja; det er kun læsning |
| Q17 | Skal en PR, der blev grøn ved genbrug, vente ved landing, hvis `main` siden er blevet rød på samme input? | Ja |
| Q18 | Skal skyggeperioden begynde forfra, når den nye mekanik er koblet på? | Ja, men tilbageblikket kan bruges som første bevis |
| Q19 | Skal en kørsel med samme input, som stadig er i gang, give nej? | **Dit valg.** Bygget som ja (forsigtigt), fordi reviewet ikke vil anbefale andet uden din accept af restrisikoen. Pris i tilbageblikket: 3 af 7 genbrug. Min anbefaling er stadig nej, når gentjekket ved landing er bygget: det, der vindes, er halvdelen af gevinsten, og det, der risikeres, er, at en kørsel, der er åben ved landing, bliver rød bagefter |
| Q20 | Skal et rødt release-build af en commit, der ikke ligger på `main`s linje, ende genbruget? | Nej. Én regel for alle fire workflows: bevis er det, der er målt for commits på `main`s linje, som den står nu. Det er en afgrænsning, ikke en påstand om hel ref-historik (D15.9). Et release-build, der nævner et tag på en af linjens commits, tæller |
| Q21 | Må kvalifikationsjobbet hente `main`s hele historik som git-objekter (22 MB på disken i Actions, et til to sekunder)? | Ja; uden den kan værktøjet ikke svare |
| Q22 | Skal et overlap mellem en rød og en grøn kørsel på samme input være et nej, selv om den grønne sluttede sidst? | Ja (reviewet er enigt) |
| Q23 | Skal en kæde, der blev afbrudt, mens den kørte (annulleret eller timeout), tælle som rød? | Ja (reviewet er enigt). Ellers kan en kæde, der hænger, stå som "intet bevis", mens et ældre grønt bliver ved med at træde i stedet. Prisen: en annulleret kørsel på `main` lukker genbruget, indtil næste grønne kørsel. I rev. 13 gælder det samme et admission-job, der sluttede rødt uden at liste et trin |
| Q24 | Skal det være en skreven regel, at `main` aldrig skrives om, holdt af grenbeskyttelsen, og skal koblingen spørge GitHubs aktivitetslog og sige nej efter en omskrivning? | Ja til begge. `main` er skrevet om tre gange (sidst 11/9), alle før kæden fandtes. Værktøjet kan ikke se en omskrivning; aktivitetsloggen kan (ét kald) |
| Q25 | Skal spørgsmålet stilles af et job for sig selv og ikke af admission-jobbet (D15.16)? | Ja, og det er sådan, det er bygget (review 6579505844 støtter det, betinget af P2.1). Tokenet, der læser kørsler og checks, er så ikke i et job, der kører kandidatens tests, og release-workflowet får ingen nye rettigheder. Prisen er en runner i under et halvt minut pr. kørsel. Vælger du admission-jobbet i stedet, skal fem workflows have læseadgangen, release-workflowet iblandt |
| Q26 | Skal koden for posten (`verdict-create`, `verdict-verify`, `shadow` i `stage_b_chain.py`) og dens tests tages ud nu? | Ja, i sin egen lille PR efter denne, så dette review kun handler om koblingen. Ingen workflow kalder den længere |
