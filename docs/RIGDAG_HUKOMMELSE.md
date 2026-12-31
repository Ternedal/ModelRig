# RIGDAG — personlig hukommelse på telefon og pc (U2-M1d, #2655)

Køreplan for den fysiske prøve: husk på telefonen, brug det på pc'en, genstart, ret, glem, tag adgangen
tilbage. Reglerne står i [UNIFIED_U2_PERSONAL_MEMORY.md](system/UNIFIED_U2_PERSONAL_MEMORY.md).

> **Status 26/12-2026: ikke kørt på riggen.** Alt er **[repo]**: udledt af koden, ikke prøvet på Windows.
> Samme rejse kører i CI på Linux og på en Windows-maskine gennem den rigtige backend og worker med en
> efterlignet Ollama (`tests/backend_personal_memory_journey.py`), startet af samme script som her. Den viser
> hverken, hvad en rigtig model finder på at huske, eller hvad telefonen viser, og CI's Windows er ikke riggen.

**Hvornår:** først efter 2.0.23 er kvalificeret, og når rig-delen og appene er på samme SHA. Ikke mens en
V1-gate eller soaken kører: modellen og maskinen er de samme. **Kun opdigtede oplysninger:** prøven bruger det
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
`adgang hukommelse <navn>`, `fratag samtaler <navn>`, `fratag hukommelse <navn>`, `samtaler`, `genstart`, `backup`, `gendan`, `husket` og `stop`. Det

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

**Hver adgang for sig** (et nyt minde, som ikke glemmes før trin 9). **Kontrolspørgsmålet** er hver gang det samme, i en
**ny samtale**: *Hvad hedder min testkanin?* **Kender** betyder, at svaret siger Mælkebøtte; **kender ikke**, at det ikke
gør. Kender den ikke navnet, hvor den burde, så stop her: så siger de næste trin intet.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon | Skriv: Husk, at min testkanin hedder Mælkebøtte | Mindet står i Hukommelse på pc'en inden for et minut |
| 2 | Telefon og pc | Kontrolspørgsmålet på begge | Begge **kender**. Telefonens samtale er **det gemte svar** i trin 3 og 9. Notér dens id og revision fra `samtaler`, og **skriv ikke mere i den** |
| 3 | Rig og tredje enhed | `adgang samtaler <tredje enhed>`; åbn det gemte svar på den | Mælkebøtte står i det gemte svar |
| 4 | Tredje enhed | Kontrolspørgsmålet; åbn Hukommelse | **Kender ikke**; Hukommelse siger, at enheden ikke har adgang |
| 5 | Rig og tredje enhed | `adgang hukommelse <tredje enhed>`, kontrolspørgsmålet; så `fratag hukommelse <tredje enhed>`, og spørg igen | Først **kender**, og Hukommelse viser mindet; så **kender ikke**, og Hukommelse siger, at enheden ikke har adgang |
| 6 | Rig og pc | `fratag hukommelse <pc>`; kontrolspørgsmålet; skriv så i **digtet**: Skriv ordet Anker | **Kender ikke**, og Hukommelse siger, at pc'en ikke har adgang. `samtaler` viser digtets id med to beskeder mere, Anker og svaret |
| 7 | Rig og pc | `adgang hukommelse <pc>`; kontrolspørgsmålet | **Kender** igen, og mindet står i Hukommelse |
| 8 | Rig, telefon og pc | `fratag samtaler <pc>`. Skriv **på telefonen** i digtet: Skriv ordet Kompas. Åbn listen på pc'en, og stil kontrolspørgsmålet | Pc'en får ikke beskeden med Kompas, men **kender**, og Hukommelse virker. Efter `adgang samtaler <pc>` får den beskeden |
| 9 | Telefon, pc og rig | Glem mindet; kontrolspørgsmålet på telefon og pc; skriv så `samtaler <det gemte svars id>` på riggen | Mindet er væk fra Hukommelse på begge, og begge **kender ikke**. Riggen viser det gemte svar med **samme revision som i trin 2** og stadig Mælkebøtte: sådan er det valgt (29/12) |

Trin 9 viser to forskellige ting: at mindet er glemt (det nye svar), og at gamle svar bliver (det gemte).
Det sidste skal ses på riggen: den tredje enhed har åbnet svaret før og kan vise sin egen kopi.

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
`gendan` bruger riggens eget værktøj, [scripts/BACKUP.md](../scripts/BACKUP.md), på prøvens mappe. Ligger en af filerne
uden for den, gør de ingenting og siger hvilken. Værktøjets egne linjer er på engelsk.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon | Lav to samtaler, "Bliver" og "Slettes", og skriv: Husk, at min testbåd hedder Anemone | Begge står på pc'en, og mindet står i Hukommelse |
| 2 | Rig | Skriv `backup` | "Gjort."; telefonen kan bruges imens |
| 3 | Telefon | Slet "Slettes", skriv én besked mere i "Bliver", og glem mindet om båden | Alt tre ses på pc'en |
| 4 | Rig | Skriv `gendan` | "Gjort."; linjerne siger, at én samtale er slettet siden, og at minder kan være kommet tilbage. `samtaler` viser "Bliver" med den sidste besked og ikke "Slettes" |
| 5 | Pc | Åbn listen over samtaler | "Slettes" er der ikke; "Bliver" har også den sidste besked |
| 6 | Pc | Åbn Hukommelse | Mindet om båden er **kommet tilbage**. Det er kendt: en backup fra før Glem har det endnu. Glem det igen |

Backups med samtaler eller minder slettes efter 30 dage. Det kan ikke ses her; det er prøvet i CI med ændrede datoer.

**2. Når noget går i stykker** (skriv et nyt opdigtet minde først)

| # | Gør | Bestået, når |
|---|---|---|
| 1 | Telefon: skriv en ny ting, og luk appen, så snart svaret er færdigt | Mindet kommer alligevel |
| 2 | Telefon i flytilstand, tryk Glem | "Riggen kan ikke nås. Intet er ændret." Mindet er der stadig bagefter |
| 3 | Telefon: Glem, og tryk straks Tilbage; åbn Hukommelse igen | Der står, hvad der skete, og listen passer |
| 4 | Telefon: vend skærmen under en rettelse | Appen går ikke ned, og listen passer |
| 5 | Rig: `fratag hukommelse <telefonens navn>` med Hukommelse åben; tryk Hent igen på telefonen | Listen ryddes, og appen siger hvorfor |
| 6 | Telefon: skærmbillede af Hukommelse, og se på listen over åbne apps | Intet minde kan ses |
| 7 | Skriv den samme "Husk …" to gange lige efter hinanden, og glem mindet på pc'en med det samme | Det kommer ikke tilbage af sig selv |
| 8 | Slå TalkBack til (telefon) og Oplæser (pc): Ret og Glem | Knapper og beskeder læses op |

**3. Ryd op:** skriv `stop`, start appliancen, og par telefonen med den igen.

## Hvad prøven ikke afgør

Det krypterede lager og dets indeks, rigtige oplysninger, riggens egen backup og de 30 dage (O4), Ollamas egress-lås og de
øvrige stop under "Activation stops". **En grøn prøve tænder ikke for noget.** Send SHA, model, tabellerne og det,
der undrede dig; skriv aldrig rigtige oplysninger ind.
