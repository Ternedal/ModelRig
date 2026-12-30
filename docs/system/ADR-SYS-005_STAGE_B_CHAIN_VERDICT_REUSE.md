# ADR-SYS-005: Stage B-kædens verdikt genbruges på identisk input

**Status:** UDKAST rev. 9, 29-12-2026. Skrevet af Claude i en chat-session efter Anders' retningsbeslutning 22-12-2026 kl. 23:30 (#2275, kommentar 7970211071): ja til genbrug på identisk input, men først efter V1. Dokumentet er ikke reviewet, og nummeret er et forslag. **Rev. 3 følger implementeringen** (afsnit 10): D2 til D6 er rettet til det, koden gør, afsnit 5 siger, hvilke kontrakttests der findes, og afsnit 6 er lagt om, så listen bevises i den PR, der indfører den. **Rev. 4** tilføjer trin 3 og 4 som kode på en stakket lokal gren (afsnit 12), D10 og Q8 til Q10, gør D7 og D8 konkrete og tilføjer optællingen af skyggeperioden (afsnit 11a). **Rev. 5** tilføjer D12, Q11 og trin 5 som kode (afsnit 13): et release-build må stå på en fuld kørsel af sin egen commit. **Rev. 6** flytter grenene til `main` @ `786285f3` efter V1 og tilføjer målingen fra 20/12 til 27/12 (afsnit 14). **Rev. 7** flytter grenene til `main` @ `8c5bab24`, lægger trin 5 om, så release-generalprøvens læser (#2713) kender det, og tilføjer målingen 28/12 og Q12 (afsnit 15). **Rev. 8** lukker de tre fund i review 6542977432 af trin 1 (afsnit 10a), tilføjer Q13 (hvad et grønt push er), og lader døgnkørslen følge tidsplanen kun, mens genbruget er slået til (D8). **Rev. 9** følger den første kørsel på `main`, efter at trin 1 landede 29/12 (tog #2772): ingen verdikt blev udstedt, fordi betingelsen bad et job, der ikke kører på et push, om `success`. Rettet i udstedelsen og i optegnelsen under commit'en (afsnit 10b).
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

**D5. Kun grønne push til `main` udsteder verdikter.** Grønt betyder, at hvert job, kvalifikationskørslen kører på et push, er grønt: `exact-head-core`, Stage B og `stage-b-verdict`. `release-class` kører kun på pull requests og merge groups og er derfor sprunget over på et push; det må være sprunget over eller grønt, men ikke rødt (afsnit 10b). Andre workflows på samme commit indgår ikke, for kædens dom afhænger kun af kædens input (D4), og en rød test uden for kæden siger intet om den (Q13). Verdikten gemmes med `actions/cache`. Nøglen er miljø og fingerprint efterfulgt af den udstedende kørsel, og opslaget sker på præfikset (`restore-keys`), fordi en cache-nøgle kun kan skrives én gang: en verdikt, der er blevet for gammel, skal kunne afløses af en nyere. GitHubs cache-scope gør, at en PR-kørsel kan læse `main`s caches, men ikke andre PR'ers, og at `main` ikke kan læse en PR's (GitHub Docs, "Dependency caching reference"; ikke prøvet i dette repo). Verifikatoren håndhæver samme regel med `--allowed-ref refs/heads/main`. En PR, der ændrer kædens input, kører kæden fuldt. At den kan genbruge sin egen verdikt ved senere synk, er ikke med i første udgave.

**D6. Alt andet end en verificeret verdikt betyder fuld kørsel.** Verifikatoren beregner selv fingerprintet for den commit, der kvalificeres, og afviser på den første af disse regler, der ikke holder: form (præcis de tolv felter), skema, digest over indholdet, `mode = full`, fingerprint, listens hash, miljø, fuld kilde-SHA, tilladt ref, kørsels-id, at netop kædens ni jobs alle er `success`, tidsstempel (gyldigt og ikke i fremtiden) og alder (højst 14 dage). Hver afvisning navngiver sin regel. Ingen fil, ulæselig fil eller afvisning giver fuld kørsel. Digesten beskytter mod en beskadiget fil, ikke mod en forfalsket; tilliden til, hvem der har skrevet verdikten, kommer fra cache-scopet i D5.

**D7. Release-kandidaten får altid fuld kørsel.** Gate 1 (`software_exact_green`) kræver, at den dømte `exact-head-qualification`-kørsel på præcis pin-SHA'en selv kørte kæden: hvert af de ni kædejobs findes netop én gang i den kørsel og det forsøg, for pinnen, og er `success`. En kørsel, der genbrugte, har sprunget shards over og afvises, også når en ældre kørsel på samme commit kørte dem. Afvisningen peger på `workflow_dispatch`, som aldrig genbruger. Release-buildet på et tag kalder kæden uden genbrug.

**D8. `main` kører kæden fuldt én gang i døgnet**, også på uændret input. Det fanger drift i runner-image og Python-patch, som fingerprintet ikke ser. Workflowet `stage-b-chain-daily` kører 03:17 UTC og ved `workflow_dispatch`, uden genbrug og uden per-SHA-cachen, så præfiks, admission-kæde og alle otte shards kører på dagens runnere. En grøn kørsel udsteder en frisk verdikt. På tidsplanen kører kæden kun, når genbruget er slået til (`KALIV_STAGE_B_REUSE` er `1`): med genbruget fra er hver kørsel på `main` allerede fuld, og en døgnkørsel ville koste to en halv time uden at vise noget nyt. En dispatchet kørsel kører altid.

**D10. Den nyeste fulde kørsel på `main` afgør.** Er døgnkørslens præfiks grønt, og fejler kæden eller et shard, gemmer kørslen en fejlpost under samme nøglepræfiks som verdikterne. Opslaget tager den nyeste post for kædens input, og verifikatoren afviser en fejlpost under `jobs`-reglen. Så kører hver PR kæden fuldt, til en fuld kørsel på `main` er grøn igen og udsteder en ny verdikt. Uden D10 ville en rød døgnkørsel kun være en rød markering, mens genbruget fortsatte i op til 14 dage. Et rødt præfiks er produktkode på `main` og gemmer ingenting. Det samme gælder kvalifikationskørslen på `main` (afsnit 12): er præfikset grønt, og kæden eller et shard rødt, gemmes fejlposten. Startes en kørsel på `main` igen, kommer dens præfiks fra hovedets egen cache og er `skipped`, men dens otte shards kører; bliver de røde, gemmes fejlposten også (`admission_cache_hit`, afsnit 12a).

**D12. Et release-build må stå på en fuld kørsel af sin egen commit, og kun på den.** Release-kandidaten har allerede kørt hele kæden grønt på `main` (D7), og `build-and-release` kører i dag de otte shards én gang til på samme commit, når tagget sættes. Hver fuld kørsel af en commit på `main` gemmes derfor også under selve commit'en, grøn som verdikt og rød som fejlpost, uanset om der i forvejen findes en verdikt for kædens input. Et tag-build slår den nyeste post for sin egen commit op, og verifikatoren afviser alt, der ikke er en kørsel af netop den commit (reglen `same-commit`, som kvitteringens læser håndhæver én gang til). Samme input på en anden commit er ikke nok. Mangler posten, er den for gammel, er miljøet et andet, eller er den nyeste post rød, kører buildet kæden fuldt som i dag. D7 er uændret: gate 1 dømmer stadig kandidatens egen `exact-head-qualification`-kørsel, og den skal have kørt kæden selv.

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
| 2 | **Workflow-struktur.** Admission kører som præfiks og kæde; kæden og alle shards kører i den materialiserede mappe; skyggejobbet kan ikke fejle, og `stage-b-verdict` afhænger ikke af det. | Skrevet som tekst-pins i test 3's fil. Trin 3-delen (kun en verificeret verdikt springer kæden over, og kun hvor kalderen tillader det) er skrevet 25/12, se afsnit 12 |
| 3 | **Verdikt-verifikatoren.** Hver regel i D6 afviser for sig, også når forfalskningen er konsistent (digesten genberegnet). Mutationssweep over værktøjet. | Skrevet: `tests/workflow_stage_b_chain_verdict.py`. Sweep: se afsnit 10 |
| 4 | **Udtyndet kørsel.** Én fuld kæde i den materialiserede mappe er grøn. | Delvist: admission-kæden er grøn lokalt, og 7 af 12 kontrakter i shard `midchain-1` (afsnit 10). De otte shards sker i CI på den PR, der indfører opdelingen (afsnit 6, trin 1) |
| 5 | **Gate 1.** Pin-SHA med genbrugt verdikt giver FAIL; fuld kørsel på præcis pin-SHA giver PASS. | Skrevet 25/12: `tests/workflow_software_exact_green_assembler.py` (afsnit 12) |
| 6 | **Skyggeperioden** er dokumenteret: antal kørsler, hvor genbrug ville være sket, og at ingen af dem endte røde. | Optællingen er bygget 25/12: `scripts/stage_b_shadow_report.py` med `tests/workflow_stage_b_shadow_report.py` (afsnit 11a). Selve perioden kan først ske efter trin 1 |
| 7 | **Døgnkørsel og fejlpost** (D8, D10). Døgnkørslen kan ikke genbruge og læser ikke per-SHA-cachen; grøn giver en verdikt, verifikatoren godtager; rød kæde giver en fejlpost, verifikatoren afviser; alt andet gemmer ingenting og er et rødt trin. | Skrevet 25/12 i test 3's fil (afsnit 12) |

## 6. Implementering (efter V1)

**Trin 1. Liste, værktøj, opdeling og skygge i én PR.** Admission-slicen deles i præfiks og kæde; kæden og alle shards kører i den materialiserede mappe; skyggejobbet beregner fingerprint, slår en verdikt op og sammenligner med den kørsel, der lige er sket. Intet genbruges: kæden kører fuldt som i dag. PR'ens egen Stage B er beviset for listen. Er den rød, fordi kæden mangler en fil, rettes listen i samme PR.

**Trin 2. Skyggeperiode.** Grønne push til `main` udsteder verdikter. Hver PR-kørsel skriver i sit job-resumé, om den ville have genbrugt, og om det stemmer med den faktiske dom, og siger det samme i én notits på skyggejobbets check-run, så perioden kan tælles med `scripts/stage_b_shadow_report.py` uden at læse logs. Ét `disagree` betyder, at listen eller miljønøglen er forkert, og trin 3 stopper, til det er forklaret.

**Trin 3. Genbrug slås til.** Kædejobbene springes over, når verifikatoren siger ja, og `stage-b-verdict` accepterer den verificerede verdikt. Kræver Anders' go efter skyggeperioden.

**Trin 4. Gate 1 og døgnkørslen** (D7, D8, D10) lander sammen med trin 3 eller før.

**Trin 5. Release-buildet står på kandidatens egen fulde kørsel** (D12). Kræver posterne fra trin 1 og Anders' valg i Q11. Det er uafhængigt af trin 3 og kan slås til, mens genbrug på tværs af commits er slået fra.

Trin 3 og 4 findes som kode på en stakket lokal gren (afsnit 12). Trin 3 er slået fra, til repo-variablen `KALIV_STAGE_B_REUSE` er `1`. Trin 5 ligger på en gren oven på den (afsnit 13) og er slået fra, til repo-variablen `KALIV_STAGE_B_RELEASE_SAME_COMMIT` er `1`.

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
| Q8 | Må et push til `main` genbruge | Ja. Så kan en release-kandidat stå med en genbrugt verdikt, og gate 1 kræver en dispatchet fuld kørsel på pinnen (D7): én ekstra fuld kørsel pr. kandidat, mod én fuld kørsel pr. landing, hvis `main` aldrig genbruger |
| Q9 | Skal en rød døgnkørsel stoppe genbruget (D10) | Ja. Prisen er fulde kørsler, til `main` er grøn igen, også når fejlen var en langsom runner (0,7 % af decembers fulde kørsler ramte en tidsgrænse) |
| Q10 | Hvornår kører døgnkørslen | 03:17 UTC. Dens check-runs ligger på `main`s head, så gate 1 ser en igangværende eller rød døgnkørsel på en release-kandidat |
| Q11 | Må release-buildet stå på en fuld kørsel af samme commit på `main` i stedet for at køre kæden igen (D12) | Ja. Kandidaten beholder sin fulde kørsel (Q3, D7); det er gentagelsen ved tagget, der falder væk. På de fire seneste releases var det 86 til 158 af de 112 til 233 minutter fra tag til udgivelse |
| Q12 | Må en verdikt udstedes straks efter en landing, når commit'en på `main` har præcis samme træ som det PR-head, der lige er kvalificeret (afsnit 15) | Åbent, ikke bygget. De to dage efter V1 var det 279 af 906 minutters ventetid på PR-kørsler, næsten lige så meget som trin 3. Afgøres, når trin 1 har kørt i Actions |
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
- **Samme fejl stod i trin 5** (afsnit 13): betingelsen for den grønne optegnelse under commit'en bad også `release-class` om `success`, og det job kører hverken på et push eller på en kørsel, der sættes i gang i hånden. Ingen kørsel på `main` kunne have efterladt en grøn optegnelse, så et release-build ville aldrig have haft noget at stå på. Rettet på samme måde, med de samme udfald fra kørsel 52592624922 som prøve.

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

## 12. Trin 3 og 4 som kode, 25/12 (stakket lokal gren, ikke pushet)

Grenen `prep/stage-b-chain-verdict-reuse-step3` ligger oven på grenen i afsnit 10, på `main` @ `123d5ba5`. Seks commits: trin 3 (genbrug), D7 (gate 1), D8 med D10 (døgnkørsel og fejlpost), notitsen til landingsværktøjet, en stramning af gate 1-værktøjet og D10 i selve kvalifikations-workflowet. Skyggeperiodens optælling ligger på trin 1-grenen (afsnit 11a). Intet er kørt i GitHub Actions, og intet er slået til.

**Hvad der findes**

- **Trin 3.** `_stage_b_slices.yml` har inputtet `allow_chain_reuse` (fra som standard). Efter præfikset beregner admission-jobbet fingerprint og miljønøgle, slår en verdikt op og spørger verifikatoren. Kun exit 0 sammen med en kvittering, der navngiver denne commit og den udstedende kørsel (`receipt-run`), springer kæden og de otte shards over. Ingen fil, en ulæselig fil og enhver afvisning giver fuld kørsel, og trinnet er ikke rødt af den grund. `exact-head-qualification.yml` sender inputtet som `vars.KALIV_STAGE_B_REUSE == '1' && github.event_name != 'workflow_dispatch'`. `scripts/stage_b_verdict.sh` navngiver den udstedende kørsel og afviser en dispatchet kørsel, der genbrugte. En kørsel, der genbrugte, udsteder ingenting.
- **D7.** `scripts/kaliv_software_exact_green_assembler.py` læser for ModelRig jobbene i den dømte exact-head-kørsel og det dømte forsøg og kræver de ni kædejobs. Capture-filen gemmer dem.
- **D8 og D10.** `.github/workflows/stage-b-chain-daily.yml`, inputtet `fresh_admission` i `_stage_b_slices.yml`, og `verdict-create --record-failure` i `scripts/stage_b_chain.py`. D10 gælder også i `exact-head-qualification.yml`: en rød fuld kørsel på `main` (push eller dispatch), hvor præfikset var grønt, og den verdikt, der blev slået op, stadig kunne genbruges, gemmer en fejlpost. Trinnet ligger i skyggejobbet og kan ikke fælde kørslen; døgnkørslen er sikkerhedsnettet.
- **Gate 1-værktøjet strammet.** Et kørsels-id eller forsøg, der ikke er et tal, gav en traceback; nu afvises det, for alle fire repoer. Kaldet til `gh`, programmet fra ende til anden, sidegrænserne, VisionRig-hintet, capture-filens form og en kvalifikator, der svarer andet end QUALIFIED, har fået tests.

**Verificeret lokalt**

- `tests/workflow_stage_b_chain_verdict.py` 591 tjek (377 efter afsnit 11a), `tests/workflow_stage_b_verdict.py` 38 (21 før), `tests/workflow_software_exact_green_assembler.py` 408 (72 før), alle grønne.
- **Workflowets egne shell-trin er kørt**, taget direkte fra filerne, mod et kasseret repo: beslutningstrinnet i ni scenarier (frisk verdikt giver `reuse=true`; ingen fil, andet kæde-input, andet miljø, ulæselig, udløbet, fra fremtiden, udstedt uden for `main` og en fejlpost giver alle `reuse=false` med exit 0), identitetstrinnet, og døgnkørslens post-trin (grøn, rød kæde, rødt shard, og syv tilfælde, der ikke må gemme noget).
- **Mutationer:** 91 håndvalgte ændringer af de tre workflows, verdikt-scriptet, kvitteringstjekket og mønstret for konklusioner, alle fanget, efter at én linje, der viste sig overflødig, er fjernet. Sweep over de nye linjer i `stage_b_chain.py`: 79 mutanter, 77 fanget, de to øvrige er JSON-indrykning på en ældre linje. Sweep over hele assembleren: 158 mutanter, 150 fanget (117 før stramningen); de otte øvrige er tidsgrænsen på 120 sekunder for `gh`, to ækvivalente og grenen for en kvalifikatorfil, der ikke kan indlæses.
- **Repoets egne gates:** alle `tests/workflow_*.py` undtagen dispatcheren. De eneste røde er de tre, der kræver `pwsh`, og som også er røde på uændret `main` i samme miljø. `workflow_exact_head_concurrency` blev rød af den nye kalder og er udvidet: listen over kaldere har døgnkørslen med, og hvert workflow skal have sit eget navn, fordi admission-banen ender på `github.workflow`.

**Verificeret mod GitHub 25/12 (kun læsning)**

- Den ændrede gate 1-dom er kørt mod release-kandidaten `123d5ba5`: den dømte kørsel 51553428336 har de ni kædejobs grønne, så reglen holder af sig selv, så længe genbrug er slået fra. En rigtig kørsel uden Stage B (49638682956, en dokumentations-PR) afvises.
- `actions/runs/<id>/attempts/<n>/jobs` giver ved genkørsel af fejlede jobs hele joblisten for det nye forsøg, med forsøgets nummer (release-buildet for 2.0.22, forsøg 2: 20 jobs, alle med `run_attempt` 2).
- I de seneste 40 grønne exact-head-kørsler på `main` kørte admission-trinnet i dem alle, ingen fik det fra per-SHA-cachen. Betingelsen om, at kun en kørsel, hvor kæden selv kørte, udsteder, havde altså ikke kostet en verdikt.

**Udledt**

- At et kaldt workflow ender `success`, når admission er grøn, og shard-matricen er sprunget over af sit `if`. `stage-b-verdict` hviler på det.
- At det oversprungne shard-job vises som ét job. Gate 1-reglen afhænger ikke af navnet: den kræver de ni navngivne jobs.
- At en planlagt kørsel gemmer sin cache i `main`s scope, så PR'er kan læse den.

**Ikke verificeret**

- Alt i GitHub Actions: de tre workflows er ikke kørt, heller ikke `if: ${{ !inputs.fresh_admission }}` og boolske input mellem workflows.
- At `restore-keys` vælger den nyest oprettede post. D10 hviler på det (GitHub Docs; ikke prøvet i dette repo).

**Kendte svagheder**

- `scripts/landing_go.py` på grenen `prep/landing-go-before-green` læste en kørsel, der genbrugte, som "Stage B kørte ikke". Forliget 25/12 på begge grene: `scripts/stage_b_verdict.sh` skriver her én notits (`::notice title=stage-b-chain-verdict-reused::main run N`) på `stage-b-verdict`, og `landing_go.py` godtager dér formen grøn admission med oversprungne shards, når netop den notits findes. Hver gren har en test, der låser sin halvdel; ingen af dem afhænger af den anden for at være grøn. At notitsen får den titel i GitHub, er ikke prøvet.
- En release-kandidat, hvis push-kørsel genbrugte, skal have en dispatchet kørsel, mens pinnen er `main`s head. Uden den afviser gate 1.
- Døgnkørslens check-runs ligger på `main`s head. Samles gate 1, mens den kører, eller efter at den er endt rød, afviser assembleren, til den er grøn. Det er meningen ved drift, men en tidsgrænse på en langsom runner giver samme udfald.
- Fejlposten fra kvalifikations-workflowet skrives af et trin, der ikke kan fælde kørslen. Skrives den ikke, fortsætter genbruget, til døgnkørslen har kørt.
- Fejlposten siger `failure` for alle ni jobs, fordi kalderen kun kender det kaldte workflows samlede resultat.
- `tests/workflow_exact_head_concurrency.py` og gate 1-assembleren er Foundation Leads filer. Ændringerne er et forslag.

## 12a. Generalprøve af trin 3 med workflowets egne trin, 30/12

Efter fejlen i afsnit 10b, som hverken tests eller review fangede, er trin 3 prøvet på en anden måde end i afsnit 12: workflowets egne trin er kørt ordret, som runneren starter dem, i checkouts med kun én commit, og hvert `if:` er afgjort med GitHubs regler. Outputs er ført fra trin til job til det kaldte workflow til `needs` i kalderen, og cache-handlingerne er erstattet af en mappe. Præfikset, admission-kæden og de otte shards er sat ind som udfald; alt andet er de rigtige scripts. Værktøjet ligger uden for repoet og er ikke GitHub.

**Verificeret lokalt (17 tilfælde)**

| Tilfælde | Udfald |
|---|---|
| Grønt push til `main`, kontakten fra | Verdikt udstedt og gemt |
| PR med samme kædeinput, kontakten fra | Fuld kørsel; skyggejobbet siger `agree` |
| Samme PR, kontakten til | Verdikten træder i stedet: kæden og de otte shards springes over, `stage-b-verdict` er grøn med notitsen om genbrug og den udstedende kørsels nummer, skyggejobbet siger `not-comparable`. Hovedets egen cache gemmes ikke |
| Samme kørsel startet igen | Genbruger igen |
| PR med andet kædeinput, kontakten til | Intet at slå op; fuld kørsel |
| Dispatchet kørsel på `main`, kontakten til | Genbruger ikke og udsteder ikke |
| Grønt push til `main`, kontakten til, verdikt findes | `main` genbruger også og udsteder intet nyt |
| Kladde-PR | Stage B starter ikke; `stage-b-verdict` er grøn, skyggejobbet springes over |
| Push til `main` med rødt præfiks | Intet gemmes |
| Push til `main` med rødt shard, verdikt findes | Skyggejobbet siger `disagree`, fejlposten gemmes; en PR derefter genbruger ikke (regel `jobs`) |
| Verdikt udstedt uden for `main` under den rigtige nøgle | Afvist (regel `ref`); fuld kørsel |
| PR, hvis hoved allerede har en cache fra en fuld kørsel, kontakten til | Genbruger ikke; shards kører fra cachen |

**Fundet og rettet.** En grøn kørsel på `main` udsteder en verdikt og gemmer hovedets cache. Startes samme kørsel igen, og bliver et shard rødt, sagde skyggejobbet `disagree`, men fejlposten blev ikke gemt, fordi betingelsen krævede et grønt præfiks, og præfikset var `skipped`. En PR derefter genbrugte den gamle verdikt. Det brød D10. Nu melder det kaldte workflow, om admission-jobbet tog hovedets cache (`admission_cache_hit`), og fejlposten gemmes også dér. Efter rettelsen: fejlposten gemmes, og PR'en kører fuldt. Låst i `tests/workflow_stage_b_chain_verdict.py` (624 tjek); 7 mutationer af reglen fanges.

**Ikke verificeret**

- Intet af trin 3 har kørt i Actions: kladder springer Stage B over, og kontakten er fra. Generalprøven viser, hvordan workflowets tekst opfører sig under reglerne, ikke hvad GitHub gør.
- At et kaldt workflow ender `success`, når shard-matricen springes over af sit `if`, er stadig udledt.
- Cache-handlingernes egen opførsel: nyeste post under et nøglepræfiks, og at en PR kan læse en cache gemt på `main`.

## 13. Trin 5 som kode, 25/12 (lokal gren oven på trin 3 og 4, ikke pushet)

Gren `prep/stage-b-release-same-commit`, to commits oven på afsnit 12 (kode og tests, derefter dette dokument). Intet er kørt i GitHub Actions.

**Målt på de fire seneste releases** (GitHubs egne kørsler, læst 25/12):

| Release | Hele kæden færdig og grøn på `main`, samme commit | Tag til udgivelse | Sidste Stage B-job færdigt efter | Øvrige tests færdige efter | Jobminutter i de otte shards |
|---|---|---|---|---|---|
| v2.0.23 | 24/12 11:39 UTC, 27 timer før tagget | 137 min | 128 min | 17 min | 621 |
| v2.0.22 | 15/12 10:40 UTC, 7 timer før | 112 min | 86 min | 15 min | 524 |
| v2.0.21 | 13/12 17:03 UTC, 44 minutter før | 125 min | 117 min | 10 min | 586 |
| v2.0.20 | 14/11 14:32 UTC, 1 time før | 233 min | 158 min | 8 min | 681 (7 shards) |

Hver gang havde commit'en altså en grøn `exact-head-qualification` på `main` (et push, første forsøg) med hele kæden, før tagget blev sat, og release-buildet kørte shardene igen. Admission-delen genbruges allerede i dag gennem per-SHA-cachen; det er shardene, der gentages. Uden dem er det de øvrige tests (8 til 17 minutter) og byggetrinnene, der bestemmer ventetiden. For v2.0.23 tog byggetrinnene 9 minutter efter sidste test.

**Byggetrinnene fejlede i første forsøg i to af de fire releases**, og fejlen viste sig først, da Stage B var færdig. For v2.0.22 var det røgtesten af exe-filerne på Windows-runneren, for v2.0.20 pakningen af desktop-jar'en. Byggetrinnene startede 86 og 158 minutter efter tagget. Uden gentagelsen var de startet, da de øvrige tests var færdige, 15 og 8 minutter efter tagget.

**Hvad koden gør:**

- `scripts/stage_b_chain.py`: `verdict-verify --same-commit` afviser en verdikt, hvis `git_sha` ikke er den commit, der kvalificeres (regel `same-commit`). `receipt-run --same-commit` afviser en kvittering, hvis fulde kørsel lå på en anden commit.
- `_stage_b_slices.yml`: nyt input `allow_same_commit_reuse`, slået fra. Med det beregnes fingerprint og miljø også, når per-SHA-cachen rammer; et opslag for sig læser den nyeste post under `modelrig-stage-b-chain-commit-v1-<miljø>-<sha>-`; beslutningstrinnet starter med `--same-commit` og posten under commit'en, og kun `allow_chain_reuse` løfter reglen og læser posten under kædens input. Et genbrug på samme commit skrives som notitsen `stage-b-chain-same-commit-reuse` med kørslens nummer.
- `exact-head-qualification.yml`: skyggejobbet gemmer hver fuld kørsel af en commit på `main` under commit'en: grøn, når kæden kørte i netop den kørsel, rød, når præfikset bestod og kørslen fejlede. En kørsel, der selv genbrugte, gemmer intet.
- `stage-b-chain-daily.yml`: døgnkørslen gemmer sin post under commit'en også.
- `_tests.yml` sender valget videre. `build-and-release.yml` slår det kun til, når `KALIV_STAGE_B_RELEASE_SAME_COMMIT` er `1`, og kun for et pushet tag.
- `build-and-release.yml` får jobbet `server-tests-result`. Byggetrinnene starter kun, når `server-tests` melder `success`. Skulle et kaldt workflow med oversprungne jobs blive meldt som andet, ville de blive sprunget over, og kørslen ville ende grøn uden at udgive noget. Jobbet gør det tilfælde rødt og siger hvorfor. Intet venter på det. Siden rev. 7 har jobbet kun de job-nøgler, release-generalprøvens læser kender (afsnit 15).

**Efterprøvet lokalt:** `tests/workflow_stage_b_chain_verdict.py` har 761 kontroller (591 før). Beslutningstrinnet køres, som runneren kører det, i begge tilstande: post for egen commit, post for en anden commit med samme input, verdikt der kun ligger under kædens input, ingen post, fejlpost, ulæselig, for gammel, andet miljø, og en kontakt, der ikke er præcis `true`. `server-tests-result` køres på samme måde med hvert udfald. 40 mutanter i værktøjets nye linjer og 49 håndlavede i værktøjet og de fem workflow-filer blev alle fanget. Hele workflow-suiten: 175 grønne og de samme 3 røde, som kræver `pwsh`, som på urørt `main`.

**Dokumenteret af GitHub, ikke kørt** ([Dependency caching reference](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching), læst 25/12):

- Matcher flere caches et `restore-keys`-præfiks, hentes den senest oprettede. Det er det, "den nyeste post afgør" hviler på, her og i D10.
- En kørsel kan hente caches fra sin egen ref og fra standardgrenen. Caches deles ikke mellem to tags. En tag-kørsel kan altså læse, hvad `main` har gemt, og release-buildet for v2.0.23 gjorde det med per-SHA-cachen.
- En cache, der ikke er hentet i 7 dage, fjernes. Over 10 GB fjernes de caches, der er hentet for længst tid siden, først.

**Hverken dokumenteret eller kørt:** at `server-tests` melder `success`, når shard-matricen springes over. Derfor `server-tests-result`: holder det ikke, bliver buildet rødt med besked, i stedet for grønt uden release. For trin 3 er samme uvished ufarlig: melder `stage-b-slices` `skipped`, afviser `stage-b-verdict` kandidaten med "Stage B was skipped without an allowed reason", også når en verdikt er meldt genbrugt (`tests/workflow_stage_b_verdict.py` har tilfældet).

**Kendte svagheder:**

- Posten ligger i `actions/cache`. Er den smidt ud, eller har runneren fået en ny Python-patch siden kørslen på `main`, kører release-buildet kæden fuldt. Det koster tid, ikke sikkerhed.
- En post under en commit hentes kun af et tag-build, så den lever højst 7 dage. Sættes tagget senere end det, kører buildet kæden fuldt. På de fire seneste releases gik der mellem 44 minutter og 27 timer.
- En genkørsel på `main`, der henter per-SHA-cachen, gemmer ingen grøn post: kæden kørte ikke selv i den. Bliver dens shards røde, gemmes den røde post (rettet 30/12, afsnit 12a: før gemte den ingenting, og et release-build kunne stå på en tidligere grøn kørsel af samme commit, selv om en senere var rød).
- Et release-build, der genbruger, har ingen Stage B-shards i sin egen kørsel. Beviset er kørslen på `main`, som notitsen nævner, og den skal læses dér.

**Fravalgt:** at spørge GitHubs API, om commit'ens `exact-head-qualification` har de ni kædejobs grønne. Det ville ikke afhænge af cachen, men det kræver `actions: read` i release-workflowet, og miljøet ville ikke indgå.

## 14. Målt efter V1, 27/12

V1-manifestet for 2.0.23 blev kvalificeret 27/12 kl. 11:00, og `main` er siden flyttet to gange (#2744 og #2745). Udkastets grene er lagt om på `main` @ `786285f3e804bb8e715c97626482b34050aee3c3` uden ændringer i indholdet.

**Samme liste lagt over alle færdige kørsler med Stage B fra 20/12 til 27/12** (GitHubs kørsler og Git-objekter, læst 27/12 kl. 22:45; tiderne i tabellerne er UTC):

| | Kørsler | Jobminutter i shards | Ventetid på Stage B |
|---|---|---|---|
| Alle med Stage B | 92 | 51.602 | |
| Heraf med kædeinput, der allerede var grønt på `main` | 77 (84 %) | 43.722 (85 %) | 11.126 minutter, 185 timer |

Reglen: en grøn kørsel på `main` med samme kædeinput har afsluttet sin sidste shard, før kørslen starter. Regnet med workflowets egne tider (opslag ca. 50 sekunder inde i kørslen, verdikt gemt ca. et minut efter sidste shard) bliver tallet det samme.

De 15, der ikke ville have genbrugt: 5 ligger før periodens første færdige kørsel på `main` (tællingen starter uden verdikter), 2 er dependabot-PR'er, der ændrer `worker/requirements.txt` og derfor har deres eget kædeinput, og 8 ligger omkring de to landinger, der ændrede kædens input (20/12 og 27/12).

**Dagen efter V1 viser grænsen for genbrug.** 27/12 havde fem kørsler samme kædeinput:

| Start (UTC) | Kørsel | Ville den have genbrugt? |
|---|---|---|
| 10:31 | #2744, PR | Nej. Toget ændrede kædens input (`docs/devcontrol/**`), så det var første gang, det blev set |
| 14:52 | `main` efter #2744 | Nej. Der fandtes ingen verdikt fra `main` for det nye input |
| 15:40 | #2745, PR | Nej. Kørslen på `main` var ikke færdig |
| 17:43 | `main` efter #2745 | Nej, med under et minut. #2745 landede 17:42:57, dens kørsel startede 17:43:00, og opslaget ville ligge ca. 17:43:50. Kørslen på `main` efter #2744 sluttede sin sidste shard 17:43:21 og `stage-b-verdict` 17:43:34, og skyggejobbet gemmer først verdikten derefter |
| 19:36 | #2746, PR | Ja. Kørslen var ikke færdig ved læsningen og er ikke talt med ovenfor |

Efter en landing, der ændrer kædens input, findes der altså ingen verdikt, før kørslen på `main` er færdig, to en halv til tre timer senere. Kørsler, der starter i det vindue, kører kæden fuldt. Det følger af D5 og er ikke en fejl. I perioden skete det to gange.

**Kørslen på `main` efter en landing gentager PR'ens kørsel på et identisk træ.** I 19 af periodens 22 kørsler på `main` har commit'en præcis samme træ som et PR-head, der allerede havde en færdig grøn kørsel. Når landingen ikke ændrer kædens input, dækker trin 3 det: kørslen på `main` genbruger. Når den gør, kører `main` kæden én gang til på samme træ, og det er den kørsel, de næste venter på.

**Muligt senere trin, ikke foreslået nu:** lade kørslen på `main` stå på PR'ens kørsel, når træet er identisk. Lagt over samme periode giver det 83 af 92 i stedet for 77: seks kørsler mere (tre på `main`, tre PR'er), 2.606 jobminutter og 685 minutters ventetid, heraf 1.802 jobminutter om eftermiddagen 27/12. Det kræver, at `main` læser PR'ens kørsel gennem GitHubs API (`actions: read`), fordi en cache fra en PR ikke kan hentes fra `main`, og at en kørsel på `main` må stå på en PR-kørsel. Gevinsten er 5 % af jobminutterne oven på trin 3's 85 %, så trinnet er noteret her og ikke bygget.

## 15. Efter #2713, og målt 28/12 (lokale grene, ikke pushet)

**Grenene står på `main` @ `8c5bab243102924f0311d62feb7cd9b5036f30f9`.** Fire landinger er kommet til siden rev. 6: #2746, #2747 med #2723, #2754 og #2756. Hver gren gør samme ændring som før, bortset fra trin 5.

**Trin 5 og release-generalprøven (#2713).** `tests/workflow_release_build_rehearsal.py` læser `build-and-release.yml` med en læser, der afviser alt, den ikke kender, og trin 5 ændrer netop den fil. Uændret fejlede testen på `with` under `server-tests`. To tilpasninger:

- `server-tests-result` har kun job-nøgler, læseren kender: `needs`, `if`, `runs-on` og `steps`. Resultatet og tidsgrænsen står på trinnet. Jobbet har derfor workflowets rettigheder ligesom filens andre job (før: `permissions: {}`); det tjekker intet ud og kører én sammenligning.
- Læseren kender én ting mere: et job, der kalder et andet workflow, må sende det input (`with`). Et job med egne trin må ikke, en blok under et input afvises, og nøglerne i de fire generalprøvede job er stadig låst hele. Tre nye mutationer i testen holder det.

Den anden tilpasning ændrer Foundations test og skal ses af Foundation.

**Efterprøvet lokalt 28/12:**

- Generalprøvens test: 226 mutationer fanget (213 på `main`). Seks håndlavede brud på læserens nye linjer blev alle fanget.
- `tests/workflow_stage_b_chain_verdict.py`: 770 kontroller. 11 håndlavede mutationer i `server-tests-result` og byggejobbenes betingelser og 39 i værktøjet og de fem workflow-filer blev alle fanget.
- Alle syv grene lagt sammen: 188 af 191 workflow-tests grønne; urørt `main`: 183 af 186. De tre røde er de samme og kræver `pwsh`. Checkoutet er rent efter kørslen.
- Intet er kørt i GitHub Actions.

**Målt 28/12** (færdige kørsler med Stage B, læst kl. 21:15; tiderne er UTC):

| Start | Kørsel | Ville den have genbrugt med trin 3? |
|---|---|---|
| 01:55 | `main` efter #2746 | Ja |
| 06:50 | #2747, PR | Ja |
| 10:07 | `main` efter #2747 | Ja |
| 11:16 | #2754, PR (tog) | Nej. Toget ændrede kædens input (`worker/app/build_identity.py`) |
| 14:39 | `main` efter #2754 | Nej. Ingen verdikt for det nye input; samme træ som toget |
| 17:00 | #2756, PR (tog) | Nej. Startede tre minutter før, kørslen på `main` var færdig (17:03) |

Mønstret fra 27/12 gentog sig: en landing ændrer kædens input, `main` gentager PR'ens kørsel på samme træ, og den næste PR starter, lige før verdikten findes. Kædens input har nu ændret sig på `main` tre gange på ni dage (20/12, 27/12 og 28/12).

**Ventetiden på PR-kørslerne, 27/12 og 28/12.** Seks PR-kørsler ventede i alt 906 minutter på Stage B:

| | PR-kørsler | Ventetid |
|---|---|---|
| PR'en ændrede selv kædens input; kan ikke genbruges | #2744, #2754 | 301 min |
| Ville have genbrugt med trin 3 | #2746, #2747 | 326 min |
| Ville kun have genbrugt, hvis `main` stod på PR'ens kørsel af samme træ | #2745, #2756 | 279 min |

**Q12 (nyt, åbent).** Afsnit 14 målte "samme træ" i jobminutter over 20/12 til 27/12 og fandt 5 %. Den måling var domineret af 21/12 til 23/12, hvor kædens input ikke ændrede sig. Målt på de to dage efter V1, og på det, køen venter på, er gevinsten 279 af 906 minutter, næsten lige så meget som trin 3. Vurderingen i afsnit 14 ("ikke foreslået nu") er derfor ændret til et åbent valg.

Skitse, ikke bygget: skyggejobbet på `main` ser, at commit'ens træ er det samme som dens anden forælders (PR-headet), finder PR-headets grønne kørsel gennem GitHubs API, kontrollerer, at kæden kørte i den, og udsteder verdikten med PR-kørslen som kilde. Kørslen på `main` kører stadig kæden fuldt og afgør bagefter (D10): bliver den rød, stopper genbruget.

Hvad det koster: `actions: read` til skyggejobbet, en ny regel i verifikatoren, og at en verdikt i to en halv time hviler på en PR-kørsel i stedet for en kørsel på `main`. En PR-kørsel bruger PR'ens egne workflow-filer. Det gør kørslen på `main` efter landingen også, så i begge tilfælde er det review og klartegn, der bærer.

Forslag: afgøres, når trin 1 har kørt i Actions, og skyggeperioden har vist, at mekanikken holder. Q6 (en PR venter på `main`s igangværende kørsel) ville have fanget #2756, som startede tre minutter for tidligt, men ikke #2745, som startede 48 minutter efter landingen og ville have ventet næsten to timer.
