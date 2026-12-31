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
`adgang hukommelse <navn>`, `fratag samtaler <navn>`, `fratag hukommelse <navn>`, `genstart`, `backup`, `gendan`, `husket` og `stop`. Det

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
for sig: skriv **både** `adgang samtaler <navn>` og `adgang hukommelse <navn>` for hver af de to. `enheder` viser, hvem
der har hvad. Pc-appens lokale URL er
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

**Samtalerne for sig** (fortsæt på en anden enhed; spørgsmålene bruger ikke hukommelsen). Listen over samtaler henter
fra riggen, hver gang den åbnes; giv den et øjeblik.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Pc | Ny samtale: Skriv et kort digt om en rød cykel | Svaret slutter normalt |
| 2 | Telefon | Åbn listen over samtaler, og åbn den fra pc'en | Spørgsmål og svar står der, én gang |
| 3 | Telefon | Fortsæt i den: Gør det kortere | Svaret handler om digtet |
| 4 | Pc | Åbn listen igen, og åbn samtalen | Telefonens besked og svaret står der, én gang |
| 5 | Rig | Skriv `genstart`; gentag 3 og 4 med en ny besked | Som før; intet mangler eller står dobbelt |
| 6 | Telefon | Flytilstand til og fra, og åbn listen | Samtalen er der stadig og kan fortsættes |
| 7 | Rig | Skriv `adgang samtaler <tredje enhed>`; åbn listen på den | Den kan læse samtalerne, også et svar, der bygger på et minde |
| 8 | Tredje enhed | Ny samtale: Hvad hedder mit testprojekt? Åbn Hukommelse | Svaret kender det ikke; ingen adgang til Hukommelse |
| 9 | Rig | `fratag hukommelse <pc>`; brug begge dele på pc'en, og giv den tilbage | Samtalerne virker stadig; Hukommelse gør ikke |
| 10 | Rig | `fratag samtaler <pc>`; prøv igen, og giv den tilbage | Hukommelse virker stadig; samtaler fra riggen gør ikke |
| 11 | Telefon | Slet samtalen, og åbn listen på pc'en | Den er væk fra pc'en og kommer ikke igen efter `genstart` |

**Backup og gendannelse** (kun prøvens egne data; giv først begge enheder begge slags adgang igen). `backup` og
`gendan` bruger riggens eget værktøj, [scripts/BACKUP.md](../scripts/BACKUP.md), på prøvens mappe. Ligger en af filerne
uden for den, gør de ingenting og siger hvilken. Værktøjets egne linjer er på engelsk.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon | Lav to samtaler, "Bliver" og "Slettes", og skriv: Husk, at min testbåd hedder Anemone | Begge står på pc'en, og mindet står i Hukommelse |
| 2 | Rig | Skriv `backup` | "Gjort."; telefonen kan bruges imens |
| 3 | Telefon | Slet "Slettes", skriv én besked mere i "Bliver", og glem mindet om båden | Alt tre ses på pc'en |
| 4 | Rig | Skriv `gendan` | "Gjort."; linjerne siger, at én samtale er slettet siden, og at minder kan være kommet tilbage |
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
