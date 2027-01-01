# RIGDAG — personlig hukommelse på telefon og pc (U2-M1d, #2655)

Køreplan for den fysiske prøve: husk på telefonen, brug det på pc'en, genstart, ret, glem, tag adgangen
tilbage. Reglerne står i [UNIFIED_U2_PERSONAL_MEMORY.md](system/UNIFIED_U2_PERSONAL_MEMORY.md).

> **31. december 2026.** [V1-prøven](RIGDAG_V1.md) er gennemført. Denne særskilte prøve af personlig hukommelse mangler stadig fysisk godkendelse.
> Samme rejse kører i CI på Linux og på en Windows-maskine gennem den rigtige backend og worker med en
> efterlignet Ollama (`tests/backend_personal_memory_journey.py`), startet af samme script som her. Den viser
> hverken, hvad en rigtig model finder på at huske, eller hvad telefonen viser, og CI's Windows er ikke riggen.

**Før start** skal backend, worker og begge apps være bygget fra samme valgte commit efter 2.0.23.
Brug [planen for den samlede prøve](https://github.com/Ternedal/ModelRig/issues/2264#issuecomment-8235593237) til at afgrænse
[backup og gendannelse](../scripts/BACKUP.md). Hukommelsesprøven alene dækker ikke gendannelse af samtaler.
Vent, til andre V1-prøver og langtidstesten er færdige. De bruger samme maskine og model.
Brug **kun opdigtede oplysninger**. Prøven bruger det
ukrypterede lager. Den tænder ikke for hukommelsen på den rigtige rig og er ikke en aktivering.

## 0. Start

Stop appliancen. I et rent checkout af den SHA, der skal prøves (kræver Git, Go 1.23 eller nyere og en Python
med workerens pakker):

```powershell
ollama list
python -I scripts\personal_memory_trial.py --sha <hele SHA> --model <en model fra listen>
```

`-I` skal med: ellers kan en fil i mappen, som Git ikke nævner, køre før kontrollen. Scriptet nægter uden.

Scriptet tager koden ud af selve committen, bygger backenden, starter begge processer og giver en prompt: `par`, `enheder`, `adgang samtaler <navn>`,
`adgang hukommelse <navn>`, `fratag samtaler <navn>`, `fratag hukommelse <navn>`, `samtaler`, `genstart`, `backup`, `gendan <navn>`, `minder`, `husket` og `stop`. Det

- lægger **alt** i en ny, tom mappe og tager ingen `KALIV_*`- eller `MODELRIG_*`-indstillinger med fra vinduet;
- bruger **port 8180** og en ledig port til workeren, aldrig 8080, 8099 eller Ollamas 11434. Bruger din rig andre
  porte, så lad den være stoppet under hele prøven;
- **nægter at starte**, hvis checkoutet ikke er præcis den SHA, noget lytter på portene, eller Ollama ikke har modellen;
- spørger kun backend og worker om noget, når Windows selv siger, at scriptets egen proces er den eneste, der
  lytter på porten. Det ser efter igen nogle gange i sekundet, fra workeren er klar. Ændrer det sig, eller kan det
  ikke længere ses, stopper det begge processer og skriver `STOPPET`. Så skal prøven startes forfra;
- stopper kun sine egne processer og sletter kun sin egen mappe, når du skriver `stop`. Kan en proces ikke stoppes,
  bliver mappen liggende, og scriptet skriver procesnummeret, så du kan stoppe den i Jobliste. Slut
  altid med `stop`. Tryk ikke Ctrl+C, og luk ikke vinduet, mens prøven starter eller rydder op: så kan en proces
  blive kørende. Er det sket, så se i Jobliste efter den.

Lukkes vinduet på krydset, kan processer og mappe blive liggende. Mappen hedder `kaliv-hukommelse-…` og ligger i
Windows' midlertidige mappe.

Spørger Windows Firewall, så tillad private netværk; ellers kan telefonen ikke nå riggen.

**Modellen** er den, der foreslår, hvad der skal huskes. Chat med den samme, ellers skal Ollama skifte model efter
hvert svar.

**Par** telefon og pc (skriv `par` én gang til hver). Adgang til samtaler og til hukommelse er to ting og gives hver
for sig: skriv **både** `adgang samtaler <navn>` og `adgang hukommelse <navn>` for hver af de to. `enheder` viser, hvilken
adgang der er gemt for hver. Giv dem hver sit navn; hedder to det samme, vises et id, som bruges i stedet. Pc-appens lokale URL er
`http://127.0.0.1:8180`, stien `/api/v1/chat`; på telefonen er det riggens adresse med `:8180`. Par også en tredje enhed, hvis du har en; den skal *ikke* have
adgang til at begynde med. Telefonens parring med den rigtige rig gælder ikke her og skal laves igen bagefter.

**I appene:** riggen er valgt (ikke skyen), og **værktøjer og dokumenter er slået fra**. Kun almindelige
beskeder til riggen læser og skriver hukommelse. Tale gør det heller ikke.

**Bliver noget ikke husket,** så skriv `husket`. For hver besked, riggen har prøvet at huske, står der ét resultat:

| Resultat | Betyder |
|---|---|
| `stored` | Mindst ét nyt minde er gemt |
| `already_known` | Det stod der allerede |
| `nothing_to_remember` | Modellen foreslog intet |
| `not_accepted` | Forslaget må ikke gemmes, fx en adgangskode |
| `not_proposed` | Der kom intet brugbart forslag: modellen svarede forkert, var væk, eller workeren havde fire i gang |
| `too_many_under_way` | Mere end fire på én gang |
| `memories_changed_since` | Noget blev rettet eller glemt imens |
| `access_ended` | Enheden mistede adgangen imens |
| `not_known_to_be_stored`, `failed` | Det vides ikke. Se i Hukommelse |

Står beskeden der slet ikke, er den ikke færdig endnu, enheden havde ikke adgang, eller backenden stoppede imens.

## 1. Rejsen

Brug en **ny samtale** til hvert spørgsmål; ellers kan svaret komme fra samtalen.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon | Skriv: Husk, at mit testprojekt hedder Solsikke | Svaret slutter normalt. Notér, om det ser ud til at hænge |
| 2 | Pc | Åbn Hukommelse | Mindet står der inden for et minut. Notér sekunder |
| 3 | Pc | Ny samtale: Hvad hedder mit testprojekt? | Svaret siger Solsikke |
| 4 | Tredje enhed | Samme spørgsmål; åbn Hukommelse | Svaret kender det ikke; Hukommelse siger, at enheden ikke har adgang |
| 5 | Rig | Skriv `genstart` | "Startet igen." |
| 6 | Telefon | Ny samtale: samme spørgsmål | Solsikke |
| 7 | Pc | Ret mindet til: Husk, at mit testprojekt hedder Kornblomst | Kun den nye tekst står der |
| 8 | Telefon | Ny samtale: samme spørgsmål | Kornblomst, ikke Solsikke |
| 9 | Telefon | Åbn Hukommelse, vælg Glem, og bekræft | "✓ Glemt." |
| 10 | Pc | Hent listen igen; ny samtale: samme spørgsmål | Mindet er væk; svaret kender det ikke |
| 11 | Rig | Skriv `genstart`; spørg igen på begge | Det kommer ikke tilbage |

**Et trin er kun bestået, når det i sidste kolonne er set.** Skriv ellers FEJL eller IKKE PRØVET; en fejl, der gik over,
eller et trin, der blev sprunget over, er ikke bestået.

Skriv `samtaler` på riggen for at se, hvad **den** har: titel, antal beskeder, id, revision og det sidste spørgsmål og
svar. Scriptet spørger med sin egen enhed, som er parret fra start og forsvinder med prøvens mappe, så svaret kan ikke
komme fra en kopi i en app. Listen vises kun, når alt er læst helt og fra samme øjeblik. Står der `Ikke set`, ved man
det ikke: vent, til svarene er færdige, og skriv den igen. To samtaler kan hedde det samme; **id'et** er det samme hele
vejen, så notér det. `samtaler <id>` viser den ene med alle beskeder i fuld længde. (Er en samtale på over 500 beskeder
eller otte megabyte, står der også `Ikke set`.) Appene har også deres egne kopier; at en kendt samtale står på listen, viser ikke, at
den lige er hentet. Derfor bruger trinnene nedenfor hver gang noget nyt.

**Samtalerne for sig** (fortsæt på en anden enhed). Listen henter fra riggen, hver gang den åbnes; giv den et øjeblik.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Pc | Ny samtale: Skriv et kort digt om en rød cykel | Svaret slutter normalt; `samtaler` viser den med 2 beskeder. Notér **digtets id** |
| 2 | Telefon | Åbn listen over samtaler, og åbn den fra pc'en | Spørgsmål og svar står der, én gang |
| 3 | Telefon | Fortsæt i den: Gør det kortere | Svaret handler om digtet |
| 4 | Pc | Åbn listen igen, og åbn samtalen | Telefonens besked og svaret står der, én gang |
| 5 | Rig | Skriv `genstart`; gentag 3 og 4 med beskeden: Skriv ordet Havn | Som før; intet mangler eller står dobbelt |
| 6 | Telefon og pc | Telefonen i flytilstand. Skriv **på pc'en** i samtalen: Skriv ordet Fyrtårn | `samtaler` viser digtets id med to beskeder mere, Fyrtårn og svaret; telefonen har dem ikke |
| 7 | Telefon | Flytilstand fra; åbn listen og samtalen | Beskeden med **Fyrtårn** og svaret står der nu, én gang |
| 8 | Telefon | Fortsæt i den: Skriv ordet Bøje | Pc'en får den, når listen åbnes igen |

**Hver adgang for sig** (et nyt minde, som ikke glemmes før trin 11). **Kontrolspørgsmålet** er hver gang det samme, i en
**ny samtale**: *Hvad hedder min testkanin?* **Kender** betyder, at svaret siger Mælkebøtte; **kender ikke**, at det ikke
gør. Kender den ikke navnet, hvor den burde, så stop her: så siger de næste trin intet.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon | Skriv: Husk, at min testkanin hedder Mælkebøtte | Mindet står i Hukommelse på pc'en inden for et minut |
| 2 | Rig | Skriv `samtaler`, før nogen stiller kontrolspørgsmålet. Notér alle id'er | Listen vises |
| 3 | Telefon, så rig | Kontrolspørgsmålet **kun på telefonen**. Når svaret er færdigt: `samtaler`, og så `samtaler <det nye id>` | Der er præcis ét nyt id. Det viser spørgsmålet og et svar med Mælkebøtte, og intet andet. Det er **det gemte svar**: notér id, revision og svaret, og **skriv ikke mere i den samtale** |
| 4 | Pc | Kontrolspørgsmålet | **Kender** |
| 5 | Rig og tredje enhed | `adgang samtaler <tredje enhed>`; åbn det gemte svar fra telefonen på den | Svaret fra trin 3 står der |
| 6 | Tredje enhed | Kontrolspørgsmålet; åbn Hukommelse | **Kender ikke**; Hukommelse siger, at enheden ikke har adgang |
| 7 | Rig og tredje enhed | `adgang hukommelse <tredje enhed>`, kontrolspørgsmålet; så `fratag hukommelse <tredje enhed>`, og spørg igen | Først **kender**, og Hukommelse viser mindet; så **kender ikke**, og Hukommelse siger, at enheden ikke har adgang |
| 8 | Rig og pc | `fratag hukommelse <pc>`; kontrolspørgsmålet; skriv så i **digtet**: Skriv ordet Anker | **Kender ikke**, og Hukommelse siger, at pc'en ikke har adgang. `samtaler` viser digtets id med to beskeder mere, Anker og svaret |
| 9 | Rig og pc | `adgang hukommelse <pc>`; kontrolspørgsmålet | **Kender** igen, og mindet står i Hukommelse |
| 10 | Rig, telefon og pc | `fratag samtaler <pc>`. Skriv **på telefonen** i digtet: Skriv ordet Kompas. Åbn listen på pc'en, og stil kontrolspørgsmålet | Pc'en får ikke beskeden med Kompas, men **kender**, og Hukommelse virker. Efter `adgang samtaler <pc>` får den beskeden |
| 11 | Telefon, pc og rig | Glem mindet; kontrolspørgsmålet på telefon og pc; skriv så `samtaler <det gemte svars id>` på riggen | Mindet er væk fra Hukommelse på begge, og begge **kender ikke**. Riggen viser id, revision og svar **præcis som noteret i trin 3**: sådan er det valgt (29/12) |

Trin 11 viser to forskellige ting: at mindet er glemt (det nye svar), og at gamle svar bliver (det gemte).
Det sidste skal ses på riggen: den tredje enhed har åbnet svaret før og kan vise sin egen kopi.
Uden en tredje enhed er trin 5, 6 og 7 IKKE PRØVET.

**Sletning af en samtale**

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Rig | Skriv `samtaler` | Digtets id står der. Notér **alle** id'er |
| 2 | Telefon | Slet digtet | Telefonen siger **ikke**, at riggen mangler at bekræfte. `samtaler` viser præcis id'erne fra trin 1 undtagen digtets |
| 3 | Pc | Åbn listen | Digtet forsvinder også her |
| 4 | Rig | Skriv `genstart`, og så `samtaler` | De samme samtaler som i trin 2, med samme id'er; digtets id er der ikke |
| 5 | Telefon og pc | Åbn listen på begge, og skriv `samtaler` igen | Digtet er ingen af stederne, og dets id er ikke på riggen |

Trin 4 er beviset for riggen; trin 3 og 5 viser kun, hvad appene gør.

**Backup og gendannelse** (kun prøvens egne data; giv først begge enheder begge slags adgang igen). `backup` og
`gendan <navn>` bruger riggens eget værktøj, [scripts/BACKUP.md](../scripts/BACKUP.md), på prøvens mappe. Før det går i
gang, ses hele prøvens mappe og alle værktøjets egne navne efter: et link, en fil med flere navne eller en plads uden for
mappen, og intet bliver gjort eller stoppet. Før `gendan` stopper
noget, lægges også hele planen for gendannelsen, så det, der ville få den til at sige nej, ses først. Mens det arbejder, spørges der igen ved hver fil. Værktøjets egne linjer er på engelsk.

Der er fire udfald, og kun **"Gjort, og det er hele backuppen."** er bestået. Delvis, afvist og ukendt står som IKKE
BESTÅET. Går starten bagefter galt, står det for sig, efter gendannelsens udfald. `minder` viser, hvad **riggen** husker, med
id og version, spurgt med scriptets egen enhed ligesom `samtaler`.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon, så rig | Ny samtale: Skriv ordet Bliver. Så `samtaler`. Ny samtale: Skriv ordet Slettes. Så `samtaler` igen | Hver gang ét nyt id. Notér det første som **Bliver** og det andet som **Slettes** |
| 2 | Rig, telefon, rig | `minder`. Ny samtale på telefonen: Husk, at min testbåd hedder Anemone. `minder` igen | Præcis ét nyt minde, om Anemone. Notér **id, version og hele teksten** |
| 3 | Rig | `samtaler`, `samtaler <Blivers id>`, og så `backup` | Slettes' id er på listen; notér alle id'er. Bliver har **præcis to beskeder**: Skriv ordet Bliver, og svaret. Behold udskriften med revisionen. Har den flere, så begynd forfra med en ny samtale. Backuppen siger "Gjort, og det er hele backuppen."; notér **navn og sha256** |
| 4 | Telefon | Slet samtalen Slettes. Skriv i Bliver: Skriv ordet Efter. Glem mindet om båden | Pc'en viser det samme efter Hent igen |
| 5 | Rig | `samtaler`, `samtaler <Blivers id>` og `minder` | Præcis id'erne fra trin 3 undtagen Slettes'. Bliver har de to beskeder fra trin 3 **ord for ord, og derefter præcis to nye** (kun antal og revision i øverste linje må være andet): Skriv ordet Efter, og svaret; revisionen er højere. Behold også den udskrift. Bådens id er der ikke |
| 6 | Rig | `gendan <navnet fra trin 3>` | "Gjort, og det er hele backuppen.", med samme navn og sha256 som i trin 3. Linjerne siger, at én samtale er slettet siden (stay so), at mindst én her har alt fra backuppen og er beholdt (kept as they are), og at minder kan være kommet tilbage. Der står ikke REPLACED eller DELETED HERE |
| 7 | Rig | `samtaler`, og `samtaler <Blivers id>` | Præcis id'erne fra trin 3 undtagen Slettes'. Bliver er **ord for ord som i trin 5**, med samme revision |
| 8 | Rig | `minder` | Bådens minde er **kommet tilbage**, med samme id, version og tekst som i trin 2. Det er kendt: en backup fra før Glem har det endnu |
| 9 | Telefon og pc | Hent listen i Hukommelse igen på begge; glem mindet om båden | Først viser begge det; så er det væk på begge og i `minder` |

Trin 7 og 8 er beviset for riggen; trin 9 viser, hvad appene gør.

Backups med samtaler eller minder slettes efter 30 dage. Det kan ikke ses her; det er prøvet i CI med ændrede datoer.

**2. Når noget går i stykker** (tag dem i rækkefølge; hvert "Husk" er en ny opdigtet ting, som ikke er brugt før)

| # | Gør | Bestået, når |
|---|---|---|
| 1 | Telefon: Husk, at min testhest hedder Rønnebær; luk appen, så snart svaret er færdigt | Mindet står i Hukommelse, når appen åbnes igen, inden for et minut |
| 2 | Telefon i flytilstand, tryk Glem ved Rønnebær | "Riggen kan ikke nås. Intet er ændret." Slå flytilstand fra, og hent listen igen: mindet er der stadig |
| 3 | Telefon: Glem Rønnebær, og tryk straks Tilbage; åbn Hukommelse igen | Der står, om det lykkedes; notér det. Hent listen igen på begge: lykkedes det, er mindet væk på begge; ellers står det på begge |
| 4 | Telefon: Husk, at min testfugl hedder Lavendel. Ret det til: Husk, at min testfugl hedder Timian; vend skærmen under rettelsen | Appen går ikke ned og siger, om det lykkedes; notér det. Hent listen igen på begge: lykkedes det, står der Timian og ikke Lavendel; ellers kun Lavendel. Begge viser det samme |
| 5 | Rig: `fratag hukommelse <telefonens navn>` med Hukommelse åben; tryk Hent igen på telefonen | Listen ryddes, og appen siger hvorfor. Efter `adgang hukommelse <telefonens navn>` og Hent igen står mindet om fuglen der |
| 6 | Telefon: skærmbillede af Hukommelse, mens mindet står der, og se på listen over åbne apps | Intet minde kan ses |
| 7 | Telefon: skriv to gange lige efter hinanden: Husk, at min testged hedder Kløver. Glem mindet på pc'en, så snart det står der | Det er der ikke efter et minut, og heller ikke efter `genstart` |
| 8 | Slå TalkBack til (telefon) og Oplæser (pc): Ret mindet om fuglen på den ene, og glem det på den anden | Knapper og beskeder læses op |

**3. Ryd op:** skriv `stop`, start appliancen, og par telefonen med den igen.

## Hvad prøven ikke afgør

Det krypterede lager og dets indeks, rigtige oplysninger, riggens egen backup og de 30 dage (O4), Ollamas egress-lås og de
øvrige stop under "Activation stops". **En grøn prøve tænder ikke for noget.** Send SHA, model, tabellerne og det,
der undrede dig; skriv aldrig rigtige oplysninger ind.
