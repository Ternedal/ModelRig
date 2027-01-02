# ADR-SYS-006: Klartegn til landing må gives, før kørslen er grøn

**Status:** VEDTAGET ved landingen af denne ændring på `main`, på Anders' `Kør merge`. Anders sagde 02-01-2027 kl. 12:13 ja til, at vedtagelsen blev skrevet med de anbefalede svar på Q1 til Q8. Review 6591099402 (NO ACCEPT samme dag) afviste svaret på Q2 og krævede Q9 afgjort udtrykkeligt: D1, D3, D4, D8, D9, D10 og D13 er skrevet om efter det. Review 6591515345 (NO ACCEPT på `7208793fe5c0266c64c77b8c33bff91e828fb86b`) krævede, at klartegnet bindes til dommens tekst og ikke kun til tidsstempler, og at en rød commit-status holder en kladde tilbage: D3, D4, D8, D10 og D13 er strammet efter det. Q2 og Q9 afventer Anders' svar (afsnit 6). Ændringen lander ikke, før de to svar står der. Historik: skrevet som udkast 24-12-2026 og udvidet 25-12-2026 med D8 til D12 og værktøjet `scripts/landing_go.py`, af Claude i en chat-session efter Anders' retningsbeslutning 22-12-2026 kl. 23:30 (#2275, kommentar 7970211071): ja til klartegn før grøn, bundet til SHA, men først efter V1. Landet 29-12-2026 i tog #2772 sammen med værktøjet, efter indholdsreview (ACCEPT 6546238937 på `dc491cc6a824af9e785bb822bb0738e16e0cb031`). V1 blev kvalificeret 27-12-2026.
**Serie:** ADR-SYS (systemniveau). **Ejer:** Anders. **Berører:** alle agenter, der lander på `main`.
**Stopreglen (A4-005) gælder:** dokumentet lander først. Reglen træder i kraft, når vedtagelsen er landet, og ikke før.

---

## 1. Kontekst

Før denne ændring skete landing på `main` kun på Anders' ord `Kør merge <fuld sha>`, givet når PR'en var grøn (HANDOFF §3 og §4.3). Fra grøn til merge gik der i perioden 1/11 til 22/12 i median 0,8 timer og i 90-percentilen 17 timer (206 landinger). De lange ventetider er nætter og arbejdsdage, hvor en PR bliver grøn, mens Anders er væk.

Mens en PR er grøn og venter, må ingen andre lande (landingsvinduer, ADR-SYS-003 afsnit 9, valg B). Ventetiden holder derfor også de andre spor tilbage.

Klartegnet er allerede bundet til en fuld SHA. Det, der afgør, om landingen er forsvarlig, er tilstanden på mergetidspunktet, ikke på det tidspunkt, ordet blev skrevet.

## 2. Beslutninger

Dette afsnit og svarene i afsnit 6 er reglens eneste tekst. HANDOFF §3 henviser hertil og gentager den ikke. `tests/workflow_landing_go_adopted.py` holder ordlyden fast og prøver hver betingelse mod værktøjet; ændres en sætning her, skal testens fingeraftryk ændres i samme ændring.

**D1. Ordet må gives før grøn.** Anders kan skrive `Kør merge <fuld sha> når grøn` på en PR, hvis kørsel ikke er færdig. Ordet gives på en dom, han har set (D4). Det gamle ord `Kør merge <fuld sha>` gælder uændret for en PR, der allerede er grøn.

**D2. Klartegnet gælder præcis den SHA.** Flytter PR'ens head sig af en hvilken som helst grund (ny commit, rebase, synk med `main`), er klartegnet bortfaldet, og der skal et nyt til. Der er ingen undtagelse for en "ren" synk i denne udgave.

**D3. Lead'en lander, når alle seks betingelser holder på samme SHA.** Den lead, der ejer landingen, slår hver betingelse op via API umiddelbart før merge, aldrig fra hukommelsen:

1. PR'en er åben, og dens head er klartegnets SHA.
2. Klartegnet står på PR'en for den SHA i en kommentar, der ikke er rettet, nævner det review, det er givet på, og fingeraftrykket af reviewets tekst, er ikke trukket tilbage og er højst 24 timer gammelt. Det review er stadig dommen på commit'en, lyder stadig, som da klartegnet blev givet, og er ældre end klartegnet (D4).
3. Det nyeste review af den SHA slutter med `LANDING-VERDICT ACCEPT <fuld sha>` (D8).
4. Hvert required check er `success` på den SHA, intet andet check er rødt, og Stage B har kørt (D11). `skipped` tæller kun, hvor workflowet selv definerer det (docs-only).
5. PR'en er ikke en kladde, er mergeable og indeholder `main`s tip (strict).
6. Der er ikke freeze, og `main` er ikke erklæret stillestående for en releasekandidat (D12).

Holder én betingelse ikke, sker der ingenting. Lead'en gætter ikke og lander ikke "næsten".

**D4. Klartegnet gives på en dom, Anders har set.** Det gives, efter at ChatGPT's accept af indholdet på den fulde SHA står på PR'en, og stadig før kørslen er grøn. Klartegnet nævner det review, det er givet på, og fingeraftrykket af reviewets tekst, som den lød (D8). Rettes reviewet bagefter, passer fingeraftrykket ikke længere, og klartegnet er bortfaldet. Klartegnet skal være skrevet efter reviewet; står de to i samme sekund, gælder det ikke. Lead'en skriver klartegnet med `go-line` og først, når reviewet på GitHub er den dom, Anders har givet den. Kommer der et nyere review af samme commit, lander intet på det gamle klartegn: slutter det nye review med en dom, er klartegnet bortfaldet, og slutter det uden, venter alt, til nogen har læst det. Det gælder også et review uden egen tekst: det kan bære sine ord som kommentarer på linjer, og dem læser værktøjet ikke. Grunden: alle agenter og ChatGPT skriver fra ejerens konto, så værktøjet kan ikke se, hvem der skrev en dom. Når klartegnet først gives, efter at Anders har set dommen, og peger på netop den, kan en dom, han ikke har set, ikke bære en landing. Fører reviewet til en ændring, flytter headet sig, og klartegnet bortfalder efter D2.

**D5. Tilbagekaldelse.** `Stop merge #N` fra Anders ophæver klartegnet med det samme.

**D6. Landingsrapporten er den samme som i dag** og nævner derudover, at klartegnet blev givet før grøn: PR, fuld SHA, ACCEPT-id, antal checks (success, skipped, failed), og tidspunkt for klartegn og merge.

**D7. Det her ændrer ikke:** tag, release og fysisk validering kræver stadig hver deres klartegn. Et landingstog får klartegn på togets egen SHA. `Kør` uden `merge` og SHA er stadig ikke et klartegn til landing.

**D8. Det, der står skrevet på PR'en, er det, der gælder.** Tre linjer, hver på sin egen linje og skrevet fra repo-ejerens konto:

| Linje | Hvor | Betydning |
|---|---|---|
| `LANDING-GO <fuld sha> review <review-id> <sha256>` | Kommentar på PR'en, skrevet af den lead, der fik Anders' ord | Klartegnet, givet på det review (D4). `<sha256>` er fingeraftrykket af reviewets tekst, som den lød. GitHubs tidsstempel på kommentaren er klartegnets tidspunkt. Er kommentaren rettet, er den ikke et klartegn. Nævner én kommentar to reviews eller to tekster for samme SHA, er den heller ikke et klartegn |
| `LANDING-STOP` | Senere kommentar på PR'en | Ophæver ethvert klartegn givet før den (D5, D13). En senere kommentar fra ejerens konto, der er rettet, tæller som et stop: den kan have været et |
| `LANDING-VERDICT ACCEPT <fuld sha>` eller `LANDING-VERDICT NO-ACCEPT <fuld sha>` | I ChatGPT's review, afgivet på netop den commit: reviewets eneste domslinje og dets sidste linje, der siger noget | Dommen. Det nyeste review af commit'en gælder, også et uden egen tekst; står to på samme tidspunkt, tæller ingen af dem som ACCEPT |

Linjer fra andre konti tæller ikke, hverken for eller imod: repoet er offentligt, og enhver kan kommentere. En dom i prosa uden linjen tæller ikke. En domslinje, der er citeret højere oppe i et review eller fulgt af mere tekst, tæller heller ikke: så skal reviewet læses. Review-blokken til ChatGPT beder om linjen som reviewets sidste.

ChatGPT's linje er dens uafhængige indholdsdom på den fulde SHA (ChatGPT's egne ord i review 6591099402). Den er ikke ejerens klartegn, ikke en tilladelse til at gøre en kladde klar, ikke en attest for CI og ikke en ret til at genbruge dommen på en anden SHA.

Værktøjet håndhæver formen: kontoen, commit'en, at domslinjen er reviewets eneste og sidste, at klartegnet ikke er rettet, nævner reviewet og dets tekst og er skrevet efter det. Tre ting kan det ikke se: hvem der skrev en linje, en kommentar, der er slettet, og om et review blev rettet, før klartegnet blev skrevet på det (afsnit 4).

**D9. ChatGPT's accept af indholdet er nok; resten slås op.** Før denne ændring gav ChatGPT først accept af indholdet og derefter en samlet ACCEPT, når CI var grøn. Det sidste skridt kan ikke ske om natten, for ChatGPT kører kun, når Anders beder om det. `LANDING-VERDICT ACCEPT <fuld sha>` betyder derfor: indholdet er accepteret til landing på præcis denne commit, forudsat at alle checks er grønne på den. At de er det, slår værktøjet op. Der kræves ingen ny dom, når kørslen er blevet grøn.

**D10. Lead'en bruger `scripts/landing_go.py`.** Værktøjet svarer på to spørgsmål. `check`: må der landes nu? Det slår de seks betingelser i D3 op og svarer LAND, WAIT eller VOID; lead'en lander kun på LAND. `ready`: må kladden gøres klar? Det slår de syv betingelser i D13 op og svarer READY, WAIT eller VOID; lead'en gør kun klar på READY. `go-line` skriver klartegnslinjen ud for det nyeste review af commit'en, med reviewets id og tekstens fingeraftryk; linjen er først et klartegn, når lead'en har skrevet den på PR'en. Værktøjet læser kun: det merger ikke, gør intet klar, kommenterer ikke og ændrer intet. Dets rapport er landingsrapporten i D6.

**D11. Stage B skal have kørt på commit'en.** Kørt betyder admission-jobbet og hver af de otte shards, ved navn og netop én gang, alle grønne i den nyeste kvalifikationskørsel på commit'en. Mangler én, er der én for meget, eller kommer en af dem fra en anden kørsel, er Stage B ikke kørt. `stage-b-verdict` er også grøn, når Stage B er sprunget over for en kladde eller en ren dokumentændring. En sådan PR er uden for denne ADR og lander efter den almindelige regel. Ét tilfælde tæller som kørt, når ADR-SYS-005 trin 3 er landet og slået til: admission-jobbet er grønt, shards er sprunget over, og `stage-b-verdict` bærer netop én notits med titlen `stage-b-chain-verdict-reused`, der navngiver den `main`-kørsel, hvis verdikt stod inde for kæden. Uden notitsen svarer værktøjet WAIT. Før trin 3 kan formen ikke opstå: shards har ingen betingelse for sig.

**D12. En stillestående `main` skal kunne ses.** Den markeres med labelen `main-standstill` på koordinationsissuet (#2275), sat af den, der erklærer releasekandidaten, og fjernet, når `main` åbner igen. Værktøjet svarer WAIT, når labelen sidder der, og kræver derudover lead'ens egen bekræftelse (`--no-standstill`). Grunden: `KALIV_FREEZE` sættes ikke under en stillestående `main` i dag (`freeze-guard` var grøn på #2719 25/12, mens `main` stod stille for 2.0.23), og agenterne kan ikke læse variablen.

**D13. Klartegnet dækker, at lead'en gør kladden klar.** En kladde kvalificeres uden Stage B og kan derfor ikke lande, før den er gjort klar. Har Anders givet klartegn på SHA'en, gør lead'en kladden klar uden at spørge igen, når `python scripts/landing_go.py ready --pr <N> --sha <fuld sha> --no-standstill` svarer READY, og kun da. READY kræver, slået op i samme øjeblik:

1. PR'en er åben, og dens head er klartegnets SHA.
2. Klartegnet er gyldigt som i D3, punkt 2.
3. Det nyeste review af SHA'en slutter med `LANDING-VERDICT ACCEPT <fuld sha>`. Uden dom, med NO-ACCEPT eller med et nyere review uden domslinje bliver kladden ved at være kladde.
4. Pushets kvalifikationskørsel findes på commit'en, og intet check og ingen commit-status på den er rød. En kladde, der gøres klar, før kørslen findes, kan miste Stage B (HANDOFF, lektie 8).
5. PR'en er mergeable og indeholder `main`s tip (strict).
6. Der er ikke freeze, og `main` er ikke erklæret stillestående for en releasekandidat (D12).
7. PR'en er en kladde.

Et WAIT fra `check` er ikke en tilladelse til at gøre noget klar; kun READY fra `ready` er det. Værktøjet gør ikke selv noget klar.

Når kladden er gjort klar, åbner lead'en landingsvinduet med en kommentar på #2275: `Landingsvindue åbent: #<N> @ <fuld sha>, gjort klar på Anders' klartegn (ADR-SYS-006 D13). Hold main stille, til vinduet er meldt lukket her.` Det er det almindelige landingsvindue fra HANDOFF. Labelen `main-standstill` sættes ikke: den er forbeholdt en releasekandidat (D12) og ville standse landingen selv. Lead'en ser derefter, at `stage-b-slices / stage-b-admission` faktisk kører på headet (lektie 8), og lander først, når `check` svarer LAND (D3). At kladden gøres klar, flytter ikke headet, så klartegnet består.

Vinduet lukkes altid med en kommentar samme sted: `Landingsvindue lukket: #<N> er landet som <merge-sha>. main er fri.` eller `Landingsvindue lukket uden landing: #<N> @ <fuld sha>, <grund>. main er fri.` Det lukkes uden landing, når `check` svarer VOID, når et check bliver rødt, eller når PR'en ikke er landet to timer efter, at den blev gjort klar. Lead'en skriver da også `LANDING-STOP` på PR'en, så klartegnet ikke kan bruges senere, og intet andet sker uden et nyt ord fra Anders.

## 3. Fravalgte alternativer

| Alternativ | Hvorfor ikke |
|---|---|
| Klartegn, der overlever en ren synk med `main` | Den største gevinst, fordi strict gør synk til det almindelige. Men så er klartegnet ikke længere bundet til én SHA, og "ren" skal bevises mekanisk (uændret PR-diff, uændrede blobs, ACCEPT på det nye head). Kan komme som en senere udgave med et værktøj, der fører beviset |
| Klartegn før dommen (det oprindelige D4) | Afvist i review 6591099402. Alle skriver fra ejerens konto, så en dom, Anders ikke havde set, kunne bære en landing |
| Særskilt konto til ChatGPT's reviews | Ville gøre dommens ophav synligt for værktøjet, så klartegnet igen kunne gives før dommen. Kræver en ny konto med egne rettigheder og skal reviewes for sig; et senere valg |
| Reviewets rettelseshistorik som bevis | Ville vise, om et review er rettet, også før klartegnet blev skrevet. REST-svaret for et review har intet felt for det, og GraphQL er lukket for lead-sessionerne (403, prøvet 02-01-2027). Fingeraftrykket i klartegnet dækker rettelser efter klartegnet |
| Auto-merge i GitHub | Binder ikke til ChatGPT's ACCEPT og kender ikke freeze eller en stillestående `main` |
| Stående klartegn pr. spor eller pr. agent | Fjerner ejerens beslutning pr. ændring. Det er ikke det, Anders har sagt ja til |
| Merge-kø | Afvist af GitHub for bruger-ejede repoer 19/11 (ADR-SYS-003 afsnit 9). Løser et andet problem: synk, ikke ventetid på klartegn |

## 4. Konsekvenser

- **Positivt:** landingen venter ikke længere på, at Anders ser en grøn kørsel. Gives ordet sammen med dommen, lander PR'en, når kvalifikationen er færdig. Landingsvinduet, hvor andre venter, bliver tilsvarende kortere.
- **Positivt:** lidt ny mekanik: tre linjer og ét værktøj, der kun læser. Samme ord, samme binding, og de samme opslag, som lead'en lavede før, nu gjort ens hver gang.
- **Pris for D4:** klartegnet kan ikke gives, før dommen foreligger. Den nat, hvor dommen mangler, venter landingen stadig til næste dag. Det er prisen for, at en dom, Anders ikke har set, ikke kan bære en landing.
- **Risiko:** Anders godkender, før han har set den færdige kørsel. Dommen har han set (D4). Værnet er D2 og D3: intet lander, medmindre netop den SHA er accepteret og grøn. Ordningen er frivillig pr. PR.
- **Risiko:** en lead lander på et forældet klartegn. Værnet er opslaget i D3, grænsen på 24 timer og `LANDING-STOP`, når et landingsvindue lukkes uden landing (D13).
- **Risiko:** et landingsvindue, der åbnes på et klartegn, holder de andre spor stille. Værnet er D13: vinduet åbnes først på READY, og det lukkes senest to timer efter.
- **Målt 2/1-2027:** efter #2809 og #2816 tager kvalifikationen med Stage B 10 til 14 minutter fra en PR er gjort klar. De syv landinger 1/1 gik i median 46 minutter fra sidste ACCEPT til landet; resten af tiden var ventetid på "klar" og "Kør merge". Gives ordet sammen med dommen, er der kun kvalifikationen tilbage (udledt, ikke målt).
- **Ikke løst:** hvem der skrev en linje. Alle agenter, ChatGPT's reviews og Anders selv går gennem ejerens konto. Reglen om ejerens konto holder fremmede ude, men kan ikke skelne dem fra hinanden. D4 gør, at en dom, Anders ikke har set, ikke kan bære en landing, så længe klartegnet kun skrives på hans ord. At det sker, er en arbejdsregel (HANDOFF §3) og ikke noget, værktøjet kan se.
- **Ikke løst:** en kommentar, der er slettet, og et review, der blev rettet, før klartegnet blev skrevet på det. Ingen af delene står i det, GitHub svarer. Den, der kan slette eller rette fra ejerens konto, kan også skrive et nyt klartegn derfra, så hullet er det samme som det ovenfor. Efter klartegnet er en rettelse af reviewet synlig: fingeraftrykket passer ikke længere.
- **Ikke løst:** rekvalifikation efter synk. Det er Stage B-genbruget (ADR-SYS-005) og valget i ADR-SYS-003 afsnit 9.

## 5. Ændring i HANDOFF

HANDOFF §3 fik 29-12-2026 tre sætninger om `Kør merge <fuld sha> når grøn` (commit `5380127`, tog #2772), mens udkastet selv sagde, at det ikke var vedtaget, og at landinger fulgte HANDOFF. De to tekster sagde altså hver sit. Med vedtagelsen står reglen ét sted, og HANDOFF §3 siger kun:

> Ordet må også gives, før kørslen er grøn: "`Kør merge <fuld sha> når grøn`". Hvornår det må gives, hvad det dækker, og hvornår lead'en lander på det, står i ADR-SYS-006 afsnit 2 og kun dér; `scripts/landing_go.py` slår betingelserne op.

"Sådan lander en PR på `main` nu", punkt 3, henviser til §3. HANDOFF's lektie 8 (se kørslen, før en kladde gøres klar) er uændret og er betingelse 4 i D13.

Labelen `main-standstill` (D12) findes ikke på repoet endnu. Den oprettes, når vedtagelsen er landet, på Anders' ord.

## 6. Valg og Anders' svar

Anders sagde 02-01-2027 kl. 12:13 ja til de anbefalede svar på Q1 til Q8. Review 6591099402 afviste samme dag svaret på Q2 ("før er tilladt") og krævede Q9 afgjort udtrykkeligt. Q2 og Q9 står derfor som anbefalinger, til Anders har svaret.

| # | Valg | Svar |
|---|---|---|
| Q1 | Gyldighed: 24 timer, kortere eller længere? | 24 timer. Dækker en nat, men ikke en weekend |
| Q2 | Må klartegnet gives før ACCEPT, eller først efter? | Afventer Anders' svar. Anbefaling efter review 6591099402 og 6591515345: først efter ACCEPT, på netop det review og den tekst, og stadig før grøn (D4) |
| Q3 | Skal ordningen også gælde landingstog? | Ja, på togets egen SHA |
| Q4 | Skal udgaven, der overlever en ren synk, undersøges efter en prøveperiode? | Ja, efter fire uger med denne udgave og med et værktøj, der fører beviset. Forarbejdet til værktøjet (#2822) fik NO ACCEPT 6586375138 og er parkeret 02-01-2027 |
| Q5 | Er de tre linjer i D8 den rigtige form? | Ja. De gør opslaget ens hver gang og kan læses af enhver. Klartegnslinjen nævner efter review 6591099402 også reviewet og efter review 6591515345 fingeraftrykket af dets tekst |
| Q6 | Er ChatGPT's accept af indholdet nok, når checks slås op mekanisk (D9)? | Ja. Ellers venter landingen stadig på, at Anders beder ChatGPT om den samlede ACCEPT |
| Q7 | Hvordan markeres en stillestående `main`: label på #2275 (D12) eller `KALIV_FREEZE=1`? | Label. `KALIV_FREEZE=1` gør alle kladder røde og kan ikke læses af agenterne |
| Q8 | Hvem lander om natten? | Den lead, der ejer landingen, ved sit eget planlagte opslag. En workflow, der selv merger, er et senere og større skridt |
| Q9 | Dækker klartegnet, at lead'en gør kladden klar og åbner og lukker landingsvinduet på #2275 uden at spørge igen (D13)? | Afventer Anders' svar. Anbefaling: ja, på betingelserne i D13 og kun på READY. Ellers kræver en landing stadig et særskilt "klar" fra Anders, og Stage B kan ikke køre på en kladde |

## 7. Grundlag

- **Verificeret:** landingsreglens ordlyd i `HANDOFF.md` §3 og §4.3 på `main` @ `123d5ba543d571c9dc8e2aeae80218347f04b4fa`. Tallene i afsnit 1 er målt via GitHub REST 22/12 (analysen på #2275, kommentar 7970146833).
- **Målt 25/12 for 16/12 til 24/12** (38 landinger): median 25 minutter fra grøn til landing. På 8 af 9 morgener havde en grøn landing ventet 2,8 til 8,0 timer, i alt 43 timer.
- **Efter review 6542977857, 29/12:** to huller i værktøjet er lukket. Det godtog et Stage B med admission og blot én shard, og det så aldrig på, hvordan en workflow-kørsel selv endte, kun på dens check-runs. Nu kræves de ni job ved navn fra kvalifikationskørslen (D11), den nyeste kørsel af hver workflow skal være endt grøn eller med alle job sprunget over, og et krævet check tæller kun fra den app, branch protection nævner for det. Værktøjet er kørt mod en rigtig klar PR (#2753 på `8b02d4a2`): 14 krævede checks grønne, Stage B kørt med 9 job.
- **Efter gen-reviewet 29/12 (ChatGPT's bemærkning, før dommen):** teksten sagde "endt grøn eller med alle job sprunget over", men værktøjet tog kørslens eget ord `skipped` for gode varer. Nu spørges kørslens job: mindst ét check-run fra kørslens egen check suite skal være listet, og hvert af dem skal være sprunget over. En kørsel, der kalder sig sprunget over, mens et af dens job kørte, eller uden at et eneste af dens job kan ses, er ikke grøn. Min egen test holdt hullet fast: den kaldte en kørsel uden et eneste listet job "alle job sprunget over" og forventede LAND. Prøvet læsende mod en rigtig commit (`8b02d4a2`, otte kørsler endt `skipped`): alle otte bekræftes af deres egne job.
- **Verificeret 25/12:** de krævede checks kan læses fra `GET /branches/main` (14 navne). `stage-b-verdict` og `freeze-guard` er ikke blandt dem, så Stage B håndhæves i dag kun af lead'ens eget opslag. Lukningen af en PR kører alle workflows igen med alle job sprunget over, og en kladde, der gøres klar, kvalificeres igen; værktøjet dømmer derfor kun den nyeste kørsel af hver workflow.
- **Værktøjet:** `tests/workflow_landing_go.py`, 182 tjek mod en falsk GitHub (137 før genbrugsreglen i D11). Mutationssweep: 289 mutanter, 278 fanget; de 11 andre ændrer kun formatering eller er ækvivalente. Over genbrugsreglens linjer 25/12: 103 mutanter og 10 håndvalgte, alle fanget. Kørt læsende mod #2692 og #2719. Annotationernes form (`annotation_level`, `title`, `message`) er læst fra GitHub på `123d5ba5`; at en notits skrevet med `::notice title=...::` får den titel, er ikke prøvet.
- **Udledt:** at de lange ventetider skyldes fravær og ikke tøven. Fordelingen passer med nætter, men årsagen er ikke målt.
- **Ikke verificeret:** hvor stor en del af ventetiden der forsvinder. Det afhænger af, hvor ofte klartegnet faktisk gives på forhånd.
- **Verificeret 02-01-2027 på `main` @ `4d461ff0bc270130b2d9764b9f3565b9caa7db18`:** sætningen om `når grøn` står i HANDOFF §3 (kom ind med commit `5380127` i tog #2772). Ordningen er aldrig brugt: ingen af de 204 PR'er, der landede 8/12 til 1/1, har en `LANDING-GO`-kommentar, og ingen af deres reviews bærer en `LANDING-VERDICT`-linje; det samme gælder #2817, #2819 og #2823. Labelen `main-standstill` findes ikke. `scripts/landing_go.py` er kørt læsende mod en klar PR (#2823, mens dens CI kørte): den læser head, klartegn, dom, checks, fletbarhed og stilstand og svarer VOID uden klartegn. De ni Stage B-job i en færdig kvalifikationskørsel (53281371152) hedder præcis det, værktøjet kræver i D11.
- **Efter review 6591099402, 02-01-2027 (NO ACCEPT på `d5d27f15f14719339fa7416afbad77a5db5849c2`):** tre fund er lukket. (1) D13 gav ingen entydig adgang til at gøre en kladde klar, og et WAIT kunne læses som en tilladelse. Nu er det et spørgsmål for sig: `ready` svarer READY, WAIT eller VOID på syv betingelser, og D13 nævner dem. (2) Et klartegn før dommen lod en dom, Anders ikke havde set, bære en landing. Nu nævner klartegnet reviewet, og værktøjet afviser et klartegn på et andet review end det, der bærer dommen, og et klartegn, der er ældre end sit review. (3) Dokument-gaten lod tre modstridende omskrivninger passere. Nu står reglen ét sted, ordlyden holdes af et fingeraftryk, hver betingelse i D3 og D13 prøves mod værktøjet, og reviewerens tre omskrivninger er negative prøver. Reviewerens to bemærkninger er også fulgt: afsnit 1 siger "før denne ændring", og domslinjen skal nu være reviewets eneste og sidste linje. Et nyere review uden domslinje standser landingen, til det er læst; det gælder også et review uden egen tekst, for det kan bære sine ord som kommentarer på linjer.
- **Efter review 6591515345, 02-01-2027 (NO ACCEPT på `7208793fe5c0266c64c77b8c33bff91e828fb86b`):** to fund er lukket. (P2.2a) Bindingen byggede på tidsstempler og på tekster, der kan rettes: et review kunne rettes efter klartegnet, og en ældre kommentar kunne rettes til at bære et klartegn. Nu bærer klartegnet fingeraftrykket af reviewets tekst, så en rettelse af reviewet efter klartegnet gør det ugyldigt; et klartegn i en rettet kommentar er ikke et klartegn; en rettet kommentar efter klartegnet tæller som et stop; og klartegnet skal være skrevet efter reviewet, så samme sekund ikke tæller. `go-line` skriver linjen ud, så fingeraftrykket ikke regnes i hånden. (P2.1b) `ready` så ikke en rød commit-status, som `check` ser. Nu holder en commit-status, der hverken er grøn eller afventer, kladden tilbage. Sagt af revieweren og stadig en grænse: gaten kan ikke fange en sætning i HANDOFF, der modsiger reglen i andre ord.
- **Verificeret 02-01-2027 efter ændringen:** `tests/workflow_landing_go.py` 448 tjek og `tests/workflow_landing_go_adopted.py` 136 tjek, begge grønne. Mutationssweep over hele værktøjet med begge tests: 508 mutanter, 499 fanget; de 9 andre ligger i kode fra før denne ændring og ændrer kun formatering eller er ækvivalente. 33 omskrivninger af dokumenterne på disk, reviewerens tre fra første runde og fire for fundene i anden iblandt, fik alle gaten til at fejle. Værktøjet er kørt læsende mod #2828: på `d5d27f15f14719339fa7416afbad77a5db5849c2` læste det ChatGPT's linje i review 6591099402 som NO-ACCEPT, den første rigtige domslinje, det har set, og på `7208793fe5c0266c64c77b8c33bff91e828fb86b` læste det linjen i review 6591515345 som NO-ACCEPT; `go-line` skrev ingen linje, fordi det nyeste review afviser. Mod #2822, hvis review er i den gamle form, svarer det, at reviewet skal læses. At en rettet kommentar har `updated_at` senere end `created_at`, er set på rigtige kommentarer på #2275.
- **Ikke verificeret 02-01-2027:** værktøjets LAND og READY på en rigtig PR. De kan først ses, når en PR bærer både klartegn og dom i den faste form. At en lead åbner og lukker et landingsvindue efter D13, er heller ikke prøvet. Det er heller ikke prøvet, om en reaktion på en kommentar flytter dens `updated_at`; gør den det, gør en reaktion på klartegnet det ugyldigt, og det fejler til den sikre side.
