# ADR-SYS-007: Dev-kanalen på riggen følger grøn main

**Status:** UDKAST, 24-12-2026. Skrevet af Claude i en chat-session efter Anders' retningsbeslutning 22-12-2026 kl. 23:30 (#2275, kommentar 7970211071): ja til at dev følger grøn `main` med natlig forprøve på riggen, men først efter V1. Landet 29-12-2026 som udkast i tog #2772 sammen med værktøjet, efter indholdsreview (ACCEPT 6546730897 på `f7be70729abe2ebb56ad368029eed26b0c166836`). Det er stadig ikke vedtaget, og nummeret er et forslag. Intet af det er prøvet på riggen, og ingen planlagt opgave er oprettet.
**Serie:** ADR-SYS (systemniveau). **Ejer:** Anders. **Berører:** riggen, dev-kanalen (`START_DEV_APPLIANCE.cmd`), `scripts/dev_follow_main.py`.
**Stopreglen (A4-005) gælder:** dokumentet lander først. Opgaven på riggen oprettes først, når det er landet og Anders har kørt den i hånden én gang.

---

## 1. Kontekst

Udviklingskanalen blev besluttet 02/09: appliancen kører direkte fra en checkout, `git pull` plus `START_DEV_APPLIANCE.cmd` giver ny kode på riggen, og intet af det er evidens. Men nogen skal stå ved riggen for at gøre det. Jeg fandt 22/12 ingen automatik for det i `deploy/`, `scripts/`, `*.cmd` eller workflows.

Konsekvensen er, at det, der kun kan ses på riggen, først ses på en rigdag. Grøn CI er ikke bevis for, at noget virker på Windows-riggen, og rigdage er få.

To ting på riggen må ikke forveksles, og det er hele sikkerhedsspørgsmålet her:

- **Kampagne-checkouten** (`C:\Users\an001\Desktop\ModelRig-git`) er kandidaten på en rigdag. Den står som en ren, detached commit på `main`. Flyttes den, er dagens evidens væk.
- **Dev-worktree'et** findes ikke endnu. Det er det eneste, automatik må røre.

## 2. Beslutninger

**D1. Ét dedikeret dev-worktree.** Det oprettes med `git worktree add` ved siden af kampagne-checkouten og tilmeldes med `dev_follow_main.py init`. Tilmeldingen er en markør i worktree'ets egen git-mappe, ikke i træet. Et worktree uden markør røres ikke, heller ikke hvis nogen peger værktøjet på det ved en fejl. `init` tilmelder kun et linket worktree (`git worktree add`) og nægter et repos primære checkout, som er det, en kampagne kører fra. Markøren navngiver worktree'et og statusmappen, den blev skrevet for, og en kørsel med en anden statusmappe afvises; så er det også givet, hvor `PAUSE` skal ligge.

**D2. "Grøn main" afgøres mekanisk, og alt skal være bevist.** Den nyeste commit på `main`, hvor (a) `exact-head-qualification` på pushet til `main` endte `success`, (b) alle check-runs på commit'en er færdige, ingen er fejlet, og `stage-b-verdict` er `success`, (c) den nyeste kørsel af hver workflow på commit'en er endt grøn (`success`, eller `skipped`, hvor kørslens egne job bekræfter det: mindst ét af dem er listet, og alle er sprunget over), (d) hvert check, branch protection kræver, findes fra den app, den nævner, og er `success` (det ene, som kun en PR kører, findes som sprunget over), og (e) ingen commit-status er rød eller afventer. Mangler noget, eller kører noget endnu, er commit'en ikke grøn. Er den nyeste ikke helt grøn, vælges den nyeste, der er. Findes ingen, sker der ingenting.

**D3. Kun fremad, kun på fuld SHA.** Worktree'et flyttes med `git fetch origin <fuld sha>` og `git checkout --detach`, og `HEAD` kontrolleres bagefter. Det flyttes ikke, hvis det har lokale ændringer eller utrackede filer, står på en gren, har en anden `origin`, eller ikke ligger bag den grønne commit.

**D4. `PAUSE` stopper en kørsel, hvor den ser filen, og `pause` siger, hvornår intet kører.** Ligger filen `PAUSE` i statusmappen ved start, spørger værktøjet ikke engang GitHub. Der ses efter den igen umiddelbart før checkout, sammen med alt det andet, der gjaldt ved starten (markør, ren, detached, samme `HEAD`), en tredje gang før appliancen startes, og mens der holdes øje (D8): før første prøve, efter hver prøve, også den sidste, og mindst hvert andet sekund i ventetiden mellem to prøver. Mellem to kig ser kørslen ikke filen: en `PAUSE`, der skrives i hånden i øjeblikket mellem kigget og selve checkoutet, stopper ikke det ene flyt, men starten bagefter, og kvitteringen siger `moved-paused`. To ting afbrydes ikke, men ventes ud: en startkommando, der allerede kører (højst 15 minutter), og en prøve, der er i gang (højst grænsen i D8, som er 30 sekunder som standard). Kun én kørsel ad gangen: en kørsel holder en lås i statusmappen, og en anden, der finder den holdt, gør ingenting. Derfor er `pause --wait-seconds N` vejen ind i en rigdag: den skriver `PAUSE` og venter, til ingen kørsel er i gang. Svarer den 0, kører intet, og den næste kørsel stopper ved start. Svarer den 3, kører en kørsel endnu. Første linje i filen er begrundelsen i kvitteringen. En rigdag begynder med `pause` og derefter `start-dev-appliance.ps1 -Stop`, så release-appliancen er tilbage.

**D5. Efter et flyt startes dev-appliancen med det eksisterende script.** `--start-dev-appliance` kalder `scripts\start-dev-appliance.ps1` fra det flyttede worktree på samme måde som `START_DEV_APPLIANCE.cmd`. Der er ingen ny startlogik. Scriptet melder selv, om appliancen kom op; kom den ikke, slutter kørslen med exit 3, og kvitteringen siger, at worktree'et er flyttet, men starten fejlede. Kom den op, men bliver ikke sund, er det exit 4 (D8).

**D6. Intet er evidens.** Hver kvittering siger `channel: dev` og `evidence: false`. Ingen gate læser statusmappen.

**D7. Intet token.** Repoet er offentligt, og værktøjet læser kun. Står `GITHUB_TOKEN` eller `GH_TOKEN` i miljøet, bruges det til at hæve rate-grænsen og skrives aldrig ud. Der lægges ingen hemmelighed i den planlagte opgave.

**D8. Efter en start holdes der øje med appliancen.** `--watch-seconds` prøver backend og worker i den tid, du angiver, med soak-gatens egen probe (`kaliv_recovery_soak_collector.probe`). Sundt betyder det samme som i gate 9, minus supervisor-heartbeatet, som står stille på dev-kanalen med vilje. Melder workeren en anden commit end den, der lige er tjekket ud, er det rødt. Én rød prøve giver exit 4. En prøve ventes højst 30 sekunder som standard. Det er en standardværdi og ikke en fast grænse: `--watch-probe-limit-seconds` sætter den fra 1 til 600 sekunder, og så længe kan en prøve, der hænger, holde låsen. Med collectorens egne timeouts tager en prøve af en appliance, der ikke svarer, omkring 15 sekunder. Har prøven ikke svaret inden grænsen, tæller den som rød, og vagten går videre uden den. `PAUSE` afslutter vagten: i ventetiden mellem to prøver inden for to sekunder, og er en prøve i gang, når den er færdig eller har nået sin grænse. Prøven afbrydes ikke, så en rød prøve går aldrig tabt til en pause. Kvitteringen siger `moved-watch-paused`, og det er exit 0, medmindre en prøve var rød. En vagt, der blev afbrudt, kalder sig aldrig sund, heller ikke når `PAUSE` kom under den sidste prøve. Det er hverken en soak eller evidens.

**D9. Mere end det kører ikke uden dig i første udgave.** Gennemgangen i afsnit 2a viser, at ingen af V1-gaterne kan køre uden opsyn på dev-appliancen, som den er. Latency om natten er et valg for sig (Q5).

## 2a. Hvilke gates kan køre uden dig

Gennemgået 24/12 mod `docs/RIGDAG_V1.md` og operatørernes kode på `main` @ `123d5ba5`.

| Gate | Uden dig? | Hvorfor |
|---|---|---|
| 2 `consciousness_live_lifecycle` | Nej | Operatoren stopper og beder om, at workeren genstartes i hånden (`consciousness_live_lifecycle_operator.py`, linje 404). Den kører desuden på valideringsstakken med scheduler- og lifecycle-flag og et approval-secret, ikke på dev-appliancen |
| 8 `end_to_end_latency` | Ikke som den er | Driveren kan tage en indspillet WAV (`--wav`) i stedet for mikrofonen. Men workeren skal køre med `KALIV_E2E_LATENCY_QUALIFICATION_ENABLED=1`, og det sætter kun valideringsstakken (`-EnableE2eLatency`), ikke `start-dev-appliance.ps1`. Svaret afspilles på riggens højttaler, medmindre `--player` peger et andet sted hen |
| 9 `recovery_soak` | Proben ja, gaten nej | Collectoren er ikke-interaktiv, men ét af dens fire felter læser release-appliancens supervisor-heartbeat, som står stille, når dev-appliancen kører. Gaten kræver desuden en Stage B. Proben genbruges i D8 |
| 3 VisionRig, 5 VoiceRig | Nej | Webcam og fysisk accept |
| 1 og 10 | Ikke relevant | CI og GitHub-autoritet, ikke noget på riggen |

Operatoren til gate 2 tager sin prompt som parameter (`prompt_fn`), så en automatisk genstart er mulig at bygge. Det er ikke gjort, og det kræver, at noget styrer valideringsstakkens processer på Windows.

## 3. Fravalgte alternativer

| Alternativ | Hvorfor ikke |
|---|---|
| Lade automatikken flytte kampagne-checkouten | Den er kandidaten på en rigdag. Et natligt flyt ville ugyldiggøre evidens uden at nogen så det |
| Følge `main`s tip uanset CI | Så står riggen om morgenen på en commit, som CI måske netop har dømt rød |
| Self-hosted GitHub-runner på riggen | Giver workflows i et offentligt repo adgang til at køre kode på riggen. Det er en anden sikkerhedsmodel end en opgave, der kun læser |
| En Windows-tjeneste eller en container | Løser intet, en planlagt opgave ikke løser, og er mere at drive |
| Beslutningslogikken i PowerShell | Den kan ikke køres i CI på Linux. I Python er alle værn prøvet mod en falsk GitHub og kasserede repoer; kun det eksisterende startscript er PowerShell |

## 4. Konsekvenser

- **Positivt:** dagens grønne `main` kører på riggen næste morgen, uden at du har stået ved den, hvis riggen er tændt.
- **Positivt:** en commit, der ikke kan starte på riggen, giver exit 3, og en, der starter, men ikke bliver oppe, giver exit 4. Kvitteringen ligger der natten efter landingen, ikke på rigdagen.
- **Ændret tilstand:** dev-appliancen stopper release-appliancen og tager portene 8080 og 8099. Det gør den også i dag, men nu sker det uden dig. Efter et natligt flyt står riggen på dev, til du kører `-Stop`.
- **Risiko:** opgaven kører, mens du arbejder på riggen. Værnene er tidspunktet og `PAUSE`.
- **Ikke løst:** telefonens APK følger ikke med. `candidate-apk.yml` bygger kun på `workflow_dispatch` og på `physical-proof/**`.
- **Ikke løst:** agenterne kan ikke læse statusmappen. Skal resultatet ud af riggen, kræver det et token med skriveadgang, og det er dit valg (Q4).

## 5. Opsætning på riggen (én gang; ikke prøvet)

PowerShell 7 som administrator. Stierne er dem, du målte 17/11.

```powershell
cd C:\Users\an001\Desktop\ModelRig-git
git fetch origin main
git worktree add --detach C:\Users\an001\Desktop\ModelRig-dev FETCH_HEAD
py -3.11 C:\Users\an001\Desktop\ModelRig-dev\scripts\dev_follow_main.py init --worktree C:\Users\an001\Desktop\ModelRig-dev --status-dir C:\Rig\ModelRig\dev-follow
py -3.11 C:\Users\an001\Desktop\ModelRig-dev\scripts\dev_follow_main.py run --worktree C:\Users\an001\Desktop\ModelRig-dev --status-dir C:\Rig\ModelRig\dev-follow --dry-run
```

Den sidste linje flytter ingenting. Den skal svare `current` eller `would-move` og nævne en SHA, du genkender. Derefter én rigtig kørsel i hånden:

```powershell
py -3.11 C:\Users\an001\Desktop\ModelRig-dev\scripts\dev_follow_main.py run --worktree C:\Users\an001\Desktop\ModelRig-dev --status-dir C:\Rig\ModelRig\dev-follow --start-dev-appliance --appliance-dir C:\Rig\ModelRig --skip-visionrig --watch-seconds 600 --watch-interval-seconds 60
```

Den holder øje i ti minutter efter starten. Den planlagte opgave oprettes først, når den kørsel har virket. Dens kommando er den samme linje, med `--watch-seconds 3600 --watch-interval-seconds 300`. Dev-appliancen åbner to konsolvinduer, så opgaven skal køre i din egen session med højeste rettigheder; om den kan køre, når du ikke er logget ind, ved jeg ikke.

Pause før en rigdag, og tilbage til release:

```powershell
py -3.11 C:\Users\an001\Desktop\ModelRig-dev\scripts\dev_follow_main.py pause --status-dir C:\Rig\ModelRig\dev-follow --reason "rigdag" --wait-seconds 900
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\an001\Desktop\ModelRig-dev\scripts\start-dev-appliance.ps1 -Stop
```

## 6. Valg, Anders skal træffe

| # | Valg | Anbefaling |
|---|---|---|
| Q1 | Er riggen tændt om natten, eller skal opgaven køre, når du logger ind? | Ved login, hvis riggen ellers er slukket. Så er den aldrig midt i dit arbejde |
| Q2 | Må riggen stå på dev-appliancen som normaltilstand mellem rigdage? | Ja. Det er meningen med dev-kanalen, og `PAUSE` plus `-Stop` er vejen tilbage |
| Q3 | Skal en dev-APK bygges på hver grøn `main`? | Ja, men som eget trin: det er en workflow-ændring, og APK'en skal kunne hentes uden token |
| Q4 | Skal kvitteringerne ud af riggen, så agenterne kan læse dem? | Ikke i første udgave. Du ser dem på riggen; trin 2 afgør, om det er nok |
| Q5 | Skal latency måles om natten? Det kræver, at `KALIV_E2E_LATENCY_QUALIFICATION_ENABLED` slås til på dev-appliancen, og en fast WAV | Ikke i første udgave. Start og sundhedsvagt fanger en commit, der ikke kan starte eller ikke bliver oppe. Latency om natten kan komme, når det har kørt en måned |

## 7. Kontrakttests

`tests/workflow_dev_follow_main.py` driver værktøjet mod en falsk GitHub og kasserede repoer:

1. Grøn kræver begge svar; én fejlet, uafsluttet eller manglende kontrol gør commit'en ikke-grøn.
2. Kun et tilmeldt worktree flyttes, kun fremad, kun rent og detached, og ikke når `PAUSE` ligger der ved start eller ved kigget umiddelbart før checkout. Et linket worktree tilmelder ikke den checkout, det er oprettet fra.
3. Uden brugbart svar fra GitHub flyttes ingenting.
4. Kommandoen bagefter kører kun efter et rigtigt flyt, og dens fejl skjules ikke.
5. En kvittering påstår aldrig at være evidens, og et token skrives aldrig ud.
6. Vagten efter en start bruger soak-gatens egen probe mod en appliance på loopback: rød prøve eller forkert commit er exit 4, og uden flyt er der ingen vagt.

## 8. Grundlag

- **Verificeret:** værktøjets `resolve` mod det rigtige GitHub 24/12 gav `123d5ba543d571c9dc8e2aeae80218347f04b4fa`, kørsel 51553428336, 27 success og 4 skipped. Det er samme commit og samme tal, som Foundation meldte grøn på #2275 kl. 12:55. Resten står i afsnit 9.
- **Udledt:** at `start-dev-appliance.ps1` returnerer, når appliancen er oppe (scriptets sidste linjer skriver "DEV-APPLIANCE OPPE"), og at exit-koden følger det. Læst, ikke kørt.
- **Ikke verificeret:** alt på riggen. Opsætningen i afsnit 5, den planlagte opgave, om dev-appliancen kan startes uden en synlig session, om dev-workeren melder sin commit i `/health/full`, og hvad telefonen ser, når riggen skifter fra release til dev. Melder workeren ingen commit, dømmes vagten på sundhed alene, og kvitteringen siger `not reported`.

## 9. Verificeret lokalt 24/12

- **Kontrakttesten:** `tests/workflow_dev_follow_main.py`, 185 tjek, alle grønne. Den kører værktøjet som det køres på riggen, mod en falsk GitHub, rigtige git-repoer og en appliance på loopback.
- **Kampagne-checkouten:** et worktree oprettet med `git worktree add` og tilmeldt med `init` flyttes; den checkout, det er oprettet fra, flyttes ikke og er stadig ren. Det er opstillingen fra afsnit 5.
- **Vagten:** den rigtige soak-probe svarer med det samme uden heartbeat og bærer workerens commit med. Sund appliance på rigtig commit giver exit 0; usund worker, fejl i tool-gaten, forkert commit eller ingen på portene giver exit 4.
- **Mutationssweep over `scripts/dev_follow_main.py`:** fuldt sweep før vagten kom til: 309 mutanter, 296 fanget. De linjer, vagten tilføjede eller ændrede, er kørt for sig: 103 mutanter, 97 fanget. Ingen overlevende ændrer en afgørelse: de er JSON-indrykning i udskrifter, ækvivalente, eller en gren, der ikke kan nås.
- **Repoets egne gates:** alle øvrige `tests/workflow_*.py` kørt på det endelige træ. De eneste tre røde kræver `pwsh` og er også røde på uændret `main` i samme miljø.

## 10. Efter review 6542978384, 29/12

ChatGPT's review af `65b68a670a183d5548aaed5814bd3485239f51e6` gav tre blokerende fund. Alle tre er rettet på grenen.

- **Checkoutet kunne flyttes uden bevis for grøn CI.** En grøn kvalifikation og `stage-b-verdict` alene var nok. Nu gælder D2 (c) til (e), og et check, der mangler, er ikke grønt. Én kørsel koster fem forespørgsler mod før to.
- **`PAUSE` skrevet, mens GitHub blev spurgt, stoppede ikke flyttet.** Nu ses der efter den igen før checkout og før start (D4), og en lås sørger for én kørsel ad gangen.
- **Et almindeligt, rent, detached checkout kunne tilmeldes ved en fejl.** Nu kan kun et linket worktree tilmeldes, og markøren er bundet til worktree og statusmappe (D1).

**Fundet af forfatteren selv samme dag, mens gen-reviewet stod åbent:** låsen holdes, mens der holdes øje, og den planlagte opgave holder øje i en time. `pause --wait-seconds 900` på en rigdag ventede derfor et kvarter og svarede 3, selv om intet længere kunne flytte sig. Nu ser vagten efter `PAUSE` mindst hvert andet sekund i ventetiden mellem to prøver og ender der (D8); hvad der gælder, mens en prøve er i gang, kom til i afsnit 11. Samtidig er D4 skrevet om, så den siger præcis, hvad `PAUSE` lover: den gamle overskrift, "`PAUSE` stopper alt", lovede mere, end en fil kan holde i øjeblikket mellem et kig og et checkout.

**Efter ChatGPT's bemærkning til #2759 samme dag:** søsterværktøjet `landing_go.py` tog en kørsels eget ord `skipped` for gode varer uden at se på dens job. Det samme stod her. Nu holdes en kørsel, der endte `skipped`, op mod sine egne job (D2 (c)): er ingen af dem listet, eller kørte et af dem, er commit'en ikke grøn. Min egen test holdt hullet fast med en kørsel uden et eneste listet job.

## 11. Efter review 6546248284, 29/12

ChatGPT's gen-review af `7a0ec80e9d231fc03c2e6dc31d565aacce449667` gav ét blokerende fund i to dele, begge i vagten (D8), og begge i det, jeg selv havde lagt til samme dag.

- **En prøve, der var i gang, blev ikke afbrudt, og teksten lovede et kig hvert andet sekund.** Det holdt kun i ventetiden. En langsom eller hængende prøve holdt låsen, og `pause --wait-seconds` kunne løbe ud. Nu har hver prøve sin egen grænse på 30 sekunder, håndhævet af vagten selv og ikke af collectorens timeouts, og D4 og D8 siger, at en prøve ventes ud og ikke afbrydes. En prøve, der ikke har svaret inden grænsen, er rød.
- **Efter den sidste prøve blev der ikke set efter `PAUSE`,** så en pause, der kom under den, gav `healthy`. Nu ses der efter `PAUSE` efter hver prøve, også den sidste. En rød prøve forbliver rød.

Prøvet med et opdigtet ur (pause under en langsom grøn og under en langsom rød sidste prøve), i rigtig tid (en prøve, der aldrig svarer) og med rigtige processer (en `PAUSE` skrevet i hånden under den sidste prøve; en appliance, der ikke svarer, mens `pause` venter).

**Efterprøvet lokalt:** `tests/workflow_dev_follow_main.py` har 251 kontroller (185 før), med rigtige Git-repoer og en efterlignet GitHub. De nye tests er røde mod den reviewede kode.

**Ikke verificeret:** låsen på Windows (`msvcrt`), `pause` på riggen, og alt det, der i forvejen ikke er prøvet dér.

## 12. To noter fra review 6546730897, 29/12

Reviewet af `f7be70729abe2ebb56ad368029eed26b0c166836` gav ACCEPT på indholdet og to noter, der ikke blokerede. De er skrevet ind her efter landingen, så dommen ikke skulle gives om på en ny head.

- **N1, efterladte hjælpetråde.** En prøve, der opgives ved grænsen, efterlader sin hjælpetråd. Hænger appliancen vedvarende, giver det én uafsluttet tråd pr. prøve i samme kørsel; en times vagt med fem minutter mellem prøverne er 13 prøver. Trådene læser kun og dør med processen. Det er ikke set i drift endnu: `unanswered_probes` i kvitteringen tæller dem, og det er tallet at holde øje med de første uger.
- **N2, 30 sekunder er en standardværdi.** D4 og D8 sagde "højst 30 sekunder", som om det var en fast grænse. De siger nu, at grænsen kan sættes fra 1 til 600 sekunder, og at det er så længe, en hængende prøve kan holde låsen. Linjen i afsnit 10 om kigget hvert andet sekund har fået samme forbehold som D8.
