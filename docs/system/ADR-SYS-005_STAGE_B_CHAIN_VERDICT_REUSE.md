# ADR-SYS-005: Stage B-kædens verdikt genbruges på identisk input

**Status:** UDKAST rev. 3, 24-12-2026. Skrevet af Claude i en chat-session efter Anders' retningsbeslutning 22-12-2026 kl. 23:30 (#2275, kommentar 7970211071): ja til genbrug på identisk input, men først efter V1. Dokumentet er ikke reviewet, og nummeret er et forslag. **Rev. 3 følger implementeringen** (afsnit 10): D2 til D6 er rettet til det, koden gør, afsnit 5 siger, hvilke kontrakttests der findes, og afsnit 6 er lagt om, så listen bevises i den PR, der indfører den.
**Rev. 10, 31-12-2026: autoriteten flyttes.** Afsnit 15 erstatter D5, D6 og D10's mekanik: verdikten læses af GitHubs egen kørselshistorik i beslutningsøjeblikket, ikke af en post i en cache. Anders valgte den vej 31/12 kl. 10:14 efter review 6562614488. Indtil afsnit 15 er koblet på workflowet, gælder det landede trin 1 uændret (skygge, afgør intet).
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

## 15. Autoritet fra kørselshistorikken, 31/12 (rev. 10)

### Hvorfor

Review 6562614488 gav trin 3 og 4 (#2761) NO ACCEPT med fem blokerende fund. De har én rod: en post i Actions-cachen fortalte selv, hvor den kom fra, hvornår og fra hvilket forsøg, og beslutningen troede på den. En genkørsel af det udstedende job kunne lave en frisk grøn post af gamle outputs (P2.2); "nyeste" var den senest gemte post, ikke den senest kørte kæde (P2.4); miljøet blev læst af det forkerte job (P2.3); hovedets egen cache kunne stå i stedet for en admission, der aldrig kørte (P2.1); en genbrugt PR kunne lande efter, at `main` var blevet rød (P2.5); og en indsat post med opdigtet oprindelse blev godtaget (N1).

### Beslutning (afløser D5, D6 og mekanikken i D10)

**D15.1. Der gemmes ingen verdikt.** `scripts/stage_b_authority.py` læser hver kendsgerning i beslutningsøjeblikket fra GitHubs API. Ingen post udstedes, gemmes, slås op eller tilbagekaldes.

**D15.2. Hvilket input.** Kandidatens kædefingerprint (D2, uændret) holdes op mod fingerprintet for den commit, hver kørsel på `main` blev lavet for. Det regnes ud her, af den commits træ, som GitHub har det, med samme udvælgelse og hash som `stage_b_chain.compute`. Intet, en kørsel eller en fil siger om sit eget fingerprint, bliver troet. En commit uden brugbar inputliste har intet fingerprint og er ikke samme input.

**D15.3. Hvad kørte.** For hvert forsøg af hver sådan kørsel læses GitHubs liste over job og trin:

- **grøn:** første forsøg; alle ni kædejob grønne i det forsøg; admission-præfikset og admission-kæden kørt i jobbet (ikke hentet fra hovedets cache); hvert shards eget trin grønt; alle ni job i ét rapporteret miljø.
- **rød:** i et hvilket som helst forsøg et rødt shard, eller en rød admission-kæde bag et grønt præfiks.
- **alt andet er intet bevis.** Et rødt præfiks er produktkode, ikke kæden (som D10).

**D15.4. Hvad er nyest.** Beviser ordnes efter, hvornår deres kædejob sluttede, som GitHub har noteret det. Det nyeste bevis for dette input afgør: rødt betyder, at kæden kører; grønt må træde i stedet, når commit'en ligger på `main`, miljøet er det, den spørgende runner selv har, og beviset ikke er ældre end grænsen (D6's 14 dage, nu regnet fra kædens afslutning).

**D15.5. Genkørsler.** En kørsel, der startes igen, kan ende et genbrug (dens røde tæller), men ikke begynde et (kun et første forsøg er grønt). Intet kan skrives, som gør gammelt bevis nyt.

**D15.6. Miljø.** Hvert af de ni job melder selv sit miljø som en notits (`stage-b-environment`). Mangler én, eller er de ikke ens, er der intet miljø, og så intet genbrug. Den spørgende runners eget miljø tages aldrig i stedet.

**D15.7. Kan GitHub ikke læses, er svaret nej.** Værktøjet slutter altid med exit 0 og et svar; `unreadable` betyder fuld kørsel.

### Sådan lukker det fundene

| Fund | Lukning |
|---|---|
| P2.2 | Der udstedes intet. Kun første forsøg er grønt, og dets tid er kædens |
| P2.4 | Rækkefølgen er kædejobbenes sluttid hos GitHub. En rød kørsel kræver ingen post for at tælle |
| N1 | Ingen post at forfalske. At en kørsel siger `main`, er ikke nok: commit'en skal ligge på `main` |
| P2.3 | Miljøet meldes af de ni job selv (kræver koblingen nedenfor) |
| P2.1 | En kørsel, hvis admission kom fra en cache, er intet bevis. Resten (gate 1 og den dispatchede release-kørsel) kræver koblingen nedenfor |
| P2.5 | Samme spørgsmål stilles igen ved landing (kræver koblingen nedenfor) |

### Hvad der er bygget i denne PR, og hvad der ikke er

**Bygget:** værktøjet, dets test og en optagelse af GitHubs eget svar for `main`-kørsel 52745374491. Værktøjet er sat på kædens egen inputliste, så en ændring af det er en ændring af input. Intet workflow bruger det endnu.

**Ikke bygget endnu (næste PR'er, i denne rækkefølge):**

1. De ni job melder miljø; admission-jobbet spørger værktøjet og melder svaret; skyggejobbet sammenligner svaret med kørslens udfald. Udstedelse, lagring og opslag af poster tages ud. Workflowet skal kunne læse Actions og checks (`actions: read`, `checks: read`). Afgør stadig intet.
2. Genbrug bag kontakten (afløser #2761), med landingsværktøjets gentjek (P2.5), gate 1's krav om, at admission kørte i den dømte kørsel, og frisk admission for den dispatchede release-kørsel (P2.1).
3. Release-buildet (afløser #2763).

### Efterprøvning

**Verificeret mod GitHub, 31/12:**

- Fingerprintet læst gennem API'et er det samme som det lokale på 8 af 8 rigtige commits (fire forskellige inputsæt).
- Hvad en genkørsel ser ud som hos GitHub, er læst af en rigtig (kørsel 52085565282): dens job har nyt forsøgsnummer og nye id'er.
- Trinnavnene, værktøjet læser, er læst af en rigtig kørsels admission-job og shard-job.
- **Tilbageblik over alle fulde Stage B-kørsler siden 28/12** (miljøet ikke bedømt, fordi ingen job meldte det dengang): for hver kørsel er spørgsmålet stillet, som det ville være blevet stillet, da dens præfiks var færdigt. 18 kørsler kunne sammenlignes: **9 gange ville svaret have været ja, og alle 9 kørsler endte grønne; 0 uenige**; 9 gange nej, fordi `main` endnu ikke havde en færdig kørsel for det input.
- Tilbageblikket viser også, at det landede skyggejob tæller for højt: det slår op, når kørslen er færdig, og ikke, når beslutningen skulle træffes. #2785's kørsel står som `agree` i optællingen, men ville have fået nej i beslutningsøjeblikket.

**Verificeret lokalt:** `tests/workflow_stage_b_authority.py`, 76 tjek. 34 mutationer af værktøjet, alle fanget.

**Ikke verificeret:**

- Intet workflow har kaldt værktøjet. Token, rettigheder og notitser er ikke prøvet i Actions.
- Hvordan GitHub lister job i et forsøg, hvor kun nogle job blev kørt igen. Reglen er lavet, så svaret ikke betyder noget: et job tæller kun i det forsøg, det selv bærer, og kun første forsøg er grønt.
- Merge group og schedule er ikke observeret.

### Nye valg til Anders

| Nr. | Spørgsmål | Anbefaling |
|---|---|---|
| Q14 | Skal en rød kørsel på `main` i ét miljø ende genbruget i alle miljøer? | Ja (det er sådan, værktøjet gør) |
| Q15 | Må kun første forsøg være grønt bevis? | Ja |
| Q16 | Må kvalifikations-workflowet få læseadgang til Actions og checks? | Ja; det er kun læsning |
| Q17 | Skal en PR, der blev grøn ved genbrug, vente ved landing, hvis `main` siden er blevet rød på samme input? | Ja |
| Q18 | Skal skyggeperioden begynde forfra, når den nye mekanik er koblet på? | Ja, men tilbageblikket kan bruges som første bevis |

