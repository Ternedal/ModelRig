# ADR-SYS-006: Klartegn til landing må gives, før kørslen er grøn

**Status:** UDKAST, 24-12-2026. Skrevet af Claude i en chat-session efter Anders' retningsbeslutning 22-12-2026 kl. 23:30 (#2275, kommentar 7970211071): ja til klartegn før grøn, bundet til SHA, men først efter V1. Dokumentet er ikke reviewet, og nummeret er et forslag.
**Serie:** ADR-SYS (systemniveau). **Ejer:** Anders. **Berører:** alle agenter, der lander på `main`.
**Stopreglen (A4-005) gælder:** dokumentet lander først. Reglen træder i kraft, når det er landet, og ikke før.

---

## 1. Kontekst

Landing på `main` sker i dag kun på Anders' ord `Kør merge <fuld sha>`, givet når PR'en er grøn (HANDOFF §3 og §4.3). Fra grøn til merge gik der i perioden 1/11 til 22/12 i median 0,8 timer og i 90-percentilen 17 timer (206 landinger). De lange ventetider er nætter og arbejdsdage, hvor en PR bliver grøn, mens Anders er væk.

Mens en PR er grøn og venter, må ingen andre lande (landingsvinduer, ADR-SYS-003 afsnit 9, valg B). Ventetiden holder derfor også de andre spor tilbage.

Klartegnet er allerede bundet til en fuld SHA. Det, der afgør, om landingen er forsvarlig, er tilstanden på mergetidspunktet, ikke på det tidspunkt, ordet blev skrevet.

## 2. Beslutninger

**D1. Ordet må gives før grøn.** Anders kan skrive `Kør merge <fuld sha> når grøn` på en PR, hvis kørsel ikke er færdig, eller hvis ACCEPT endnu ikke foreligger. Det gamle ord `Kør merge <fuld sha>` gælder uændret for en PR, der allerede er grøn.

**D2. Klartegnet gælder præcis den SHA.** Flytter PR'ens head sig af en hvilken som helst grund (ny commit, rebase, synk med `main`), er klartegnet bortfaldet, og der skal et nyt til. Der er ingen undtagelse for en "ren" synk i denne udgave.

**D3. Lead'en lander, når alle betingelser holder på samme SHA.** Den lead, der ejer landingen, slår hver betingelse op via API umiddelbart før merge, aldrig fra hukommelsen:

1. PR'ens head er klartegnets SHA.
2. ChatGPT har givet ACCEPT på den fulde SHA, og der er ikke kommet et senere NO ACCEPT på den.
3. Alle required checks er `success` på den SHA. `skipped` tæller kun, hvor workflowet selv definerer det (docs-only).
4. PR'en er mergeable og indeholder `main`s tip (strict).
5. Der er ikke freeze, og `main` er ikke erklæret stillestående for en releasekandidat.
6. Klartegnet er ikke trukket tilbage og er højst 24 timer gammelt.

Holder én betingelse ikke, sker der ingenting. Lead'en gætter ikke og lander ikke "næsten".

**D4. Rækkefølgen mellem klartegn og ACCEPT er fri.** Begge skal foreligge på samme SHA på mergetidspunktet. Fører reviewet til en ændring, flytter headet sig, og klartegnet bortfalder efter D2.

**D5. Tilbagekaldelse.** `Stop merge #N` fra Anders ophæver klartegnet med det samme.

**D6. Landingsrapporten er den samme som i dag** og nævner derudover, at klartegnet blev givet før grøn: PR, fuld SHA, ACCEPT-id, antal checks (success, skipped, failed), og tidspunkt for klartegn og merge.

**D7. Det her ændrer ikke:** tag, release og fysisk validering kræver stadig hver deres klartegn. Et landingstog får klartegn på togets egen SHA. `Kør` uden `merge` og SHA er stadig ikke et klartegn til landing.

## 3. Fravalgte alternativer

| Alternativ | Hvorfor ikke |
|---|---|
| Klartegn, der overlever en ren synk med `main` | Den største gevinst, fordi strict gør synk til det almindelige. Men så er klartegnet ikke længere bundet til én SHA, og "ren" skal bevises mekanisk (uændret PR-diff, uændrede blobs, ACCEPT på det nye head). Kan komme som en senere udgave med et værktøj, der fører beviset |
| Auto-merge i GitHub | Binder ikke til ChatGPT's ACCEPT og kender ikke freeze eller en stillestående `main` |
| Stående klartegn pr. spor eller pr. agent | Fjerner ejerens beslutning pr. ændring. Det er ikke det, Anders har sagt ja til |
| Merge-kø | Afvist af GitHub for bruger-ejede repoer 19/11 (ADR-SYS-003 afsnit 9). Løser et andet problem: synk, ikke ventetid på klartegn |

## 4. Konsekvenser

- **Positivt:** en PR, der bliver grøn kl. 02, lander kl. 02 og ikke næste formiddag. Landingsvinduet, hvor andre venter, bliver tilsvarende kortere.
- **Positivt:** ingen ny mekanik. Samme ord, samme binding, samme opslag, som lead'en laver i dag.
- **Risiko:** Anders godkender, før han har set den færdige kørsel og ACCEPT. Værnet er D2 og D3: intet lander, medmindre netop den SHA er accepteret og grøn. Ordningen er frivillig pr. PR.
- **Risiko:** en lead lander på et forældet klartegn. Værnet er opslaget i D3 og grænsen på 24 timer.
- **Ikke løst:** rekvalifikation efter synk. Det er Stage B-genbruget (ADR-SYS-005) og valget i ADR-SYS-003 afsnit 9.

## 5. Ændring i HANDOFF

§3, punktet om `kør`, får tilføjet efter sætningen om `Kør merge <fuld sha>`:

> Ordet må også gives, før kørslen er grøn: "`Kør merge <fuld sha> når grøn`". Lead'en lander da, når betingelserne i ADR-SYS-006 D3 holder på præcis den sha, og ellers ikke. Flytter headet sig, er klartegnet bortfaldet.

## 6. Valg, Anders skal træffe

| # | Valg | Anbefaling |
|---|---|---|
| Q1 | Gyldighed: 24 timer, kortere eller længere? | 24 timer. Dækker en nat, men ikke en weekend |
| Q2 | Må klartegnet gives før ACCEPT (D4), eller først efter? | Før er tilladt. Betingelsen er, at begge findes på samme SHA ved merge |
| Q3 | Skal ordningen også gælde landingstog? | Ja, på togets egen SHA |
| Q4 | Skal udgaven, der overlever en ren synk, undersøges efter en prøveperiode? | Ja, efter fire uger med denne udgave og med et værktøj, der fører beviset |

## 7. Grundlag

- **Verificeret:** landingsreglens ordlyd i `HANDOFF.md` §3 og §4.3 på `main` @ `123d5ba543d571c9dc8e2aeae80218347f04b4fa`. Tallene i afsnit 1 er målt via GitHub REST 22/12 (analysen på #2275, kommentar 7970146833).
- **Udledt:** at de lange ventetider skyldes fravær og ikke tøven. Fordelingen passer med nætter, men årsagen er ikke målt.
- **Ikke verificeret:** hvor stor en del af ventetiden der forsvinder. Det afhænger af, hvor ofte klartegnet faktisk gives på forhånd.
