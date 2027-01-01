# RIGDAG — samme Kaliv på telefon, tablet og pc (U4 og U5)

To ting, som kun kan ses på rigtige enheder: om det er **den samme Kaliv**, der svarer overalt, og om apperne kan
bruges, som de er tegnet. Prøven kører i den samme adskilte rig som [RIGDAG_HUKOMMELSE.md](RIGDAG_HUKOMMELSE.md) og
bruger dens start, parring og oprydning.

> **Status 1/1-2027: ikke kørt på riggen.** Alt er **[repo]**. I CI er det set gennem den rigtige backend og worker med
> en efterlignet model, at personens tekst når frem i almindelig chat og i spørgsmål til dokumenter
> (`tests/backend_personal_memory_journey.py`). Hvad en rigtig model gør med den, ved vi først efter prøven.

Kun opdigtede oplysninger. En grøn prøve tænder ikke for noget.

## 0. Før start

- Rig, telefon og pc som i RIGDAG_HUKOMMELSE.md, afsnit 0. Tablet, hvis den er ved hånden; ellers IKKE PRØVET.
- **Dine egne samtaler skal holdes helt udenfor.** Prøven ændrer parring og indstillinger i appen, og at lægge den
  gamle udgave tilbage gendanner dem ikke.
  - **Telefon og tablet:** brug en enhed, der ikke har din daglige Kaliv. Installér ikke oven i den. Har du ingen, er
    enhedens trin IKKE PRØVET.
  - **Pc:** luk den daglige Kaliv helt, og start prøvens udgave med sin egen mappe til data (jar-filen er kittets):

    ```powershell
    $Pc = "$env:USERPROFILE\kaliv-proeve-pc"
    if (Test-Path $Pc) { throw "$Pc findes allerede" }
    New-Item -ItemType Directory $Pc | Out-Null
    java "-Duser.home=$Pc" -jar "<jar-filen>"
    ```

    Gå kun videre, når appen er **tom og ikke parret**. Ser du en af dine egne samtaler, så luk den og stop. Bruges
    appen igen i samme prøve, er det kun den sidste linje, i samme vindue. Mappen kan slettes bagefter.
- Læg på forhånd tekstfilen til trin 6 på telefonen.
- **Dokumenter** kræver modellen `nomic-embed-text` i `ollama list`.
- **Tale** kræver, at prøvens Python også har pakkerne i `worker\requirements-release-voice.txt`. Uden dem er afsnit 2
  IKKE PRØVET; resten kan godt køres.
- **Værktøjer** er slået fra i den adskilte rig. Trin med værktøjer er derfor ikke med her.

I prompten på riggen vælger `person til` prøvens egen person. Hun hedder Freja, og **hvert svar skal begynde med ordet
Kornmod**. Det er mærket: ser eller hører du det, fulgte modellen hendes tekst. `person fra` slår hende fra igen.

Én undtagelse: en model kan glemme at følge sin tekst. Mangler Kornmod, så stil det samme spørgsmål igen i en ny
samtale. Mangler det **to gange i træk**, er trinnet FEJL. Skriv, hvor mange forsøg der skulle til.

## 1. Samme Kaliv på skrift

Riggen er valgt som kilde, og værktøjer er slået fra. Ny samtale til hvert trin.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon og pc | Uden person: Hvem er du? | Begge siger Kaliv. **Intet Kornmod.** Notér begge svar ord for ord |
| 2 | Rig | `person til` | "Gjort." |
| 3 | Telefon | Hvem er du? | Begynder med Kornmod, og hun siger Freja |
| 4 | Pc | Hvem er du? | Det samme |
| 5 | Telefon | Skriv i samtalen fra trin 1: Og hvem er du nu? | Begynder med Kornmod |
| 6 | Telefon | Tilføj en tekstfil med linjen: Testbåden Anemone er malet grøn: tryk **RAG**, så den er til, så de tre prikker øverst, **Kilder: alle** og **+ Tilføj dokument…** (pc-appen kan ikke tilføje). Spørg: Hvilken farve har testbåden? | Begynder med Kornmod, og svaret er grøn |
| 7 | Telefon, så pc | RAG til på telefonen, knappen **Dokumenter** ved beskedfeltet på pc'en, ikke menuen til venstre, og vælg **Alle kilder**. Spørg: Hvem har malet testbåden? | Svaret siger, at det ikke står der eller ikke vides. **Et opdigtet navn er FEJL** |
| 8 | Pc | Dokumenter til: Hvilken farve har testbåden? | Som trin 6 |
| 9 | Rig | `genstart`; spørg Hvem er du? på telefonen | Kornmod |
| 10 | Tablet, hvis den er der | `person til`: Hvem er du? Så `person fra`, ny samtale: Hvem er du? | Kornmod, og så intet Kornmod |
| 11 | Rig | `person fra`; gentag trin 1, 6 og 7 | Intet Kornmod; svarene om båden er stadig rigtige |

Trin 7 med og uden person viser, om dokumentsvar er **lige så stramme** som før. Digter den kun med personen, er det et
fund, selv om resten er bestået.

## 2. Samme Kaliv i tale

Kun telefon og tablet; pc-appen har ingen mikrofon. Riggens egen model er valgt.

| # | Gør | Bestået, når |
|---|---|---|
| 1 | `person fra`. Spørg højt: Hvem er du? | Hun siger Kaliv og svarer kort, som på skrift |
| 2 | Samme spørgsmål tre gange mere. Tag tid fra trykket på **Tryk for at sende**, til det **første ord høres** | Ingen grænse. Notér alle fire tider, den første for sig |
| 3 | `person til`. Spørg højt: Hvem er du? | Det første ord er Kornmod |
| 4 | Tag tid som i trin 2, tre gange | Notér tiderne. Er de tydeligt længere end i trin 2, er det et fund |
| 5 | Tryk på **Tryk for at afbryde** midt i et langt svar, og spørg om noget nyt | Hun tier, og det nye svar kommer |
| 6 | Rig: `person fra` | "Gjort." Ellers svarer Freja også i resten af prøven |

Modellen har været brugt i afsnit 1, så ingen af tiderne er vist at være en kold start. Sammenlign kun tider fra samme model. Tiden i 2.0.23 på samme telefon er den rigtige målestok, hvis den kan
tages samme dag.

## 3. Apperne i hånden

Telefon **stående** først, så liggende, og så tablet. Skærmbillede af alt, der ser forkert ud.

| # | Gør | Bestået, når |
|---|---|---|
| 1 | Åbn appen med en gemt samtale | "Fortsæt" viser den rigtige samtale og åbner den |
| 2 | Start en ny samtale, og tryk i feltet, så tastaturet kommer frem | Feltet og Send er synlige; intet er skåret af |
| 3 | Vend skærmen med en halv besked i feltet | Teksten står der stadig, og samtalen er den samme |
| 4 | Sæt Androids skriftstørrelse til den største; åbn startskærm, samtale og indstillinger | Alt kan læses eller rulles frem; ingen knap er væk |
| 5 | Stadig største skrift: vedhæft et billede med et langt filnavn | Navnet og knapperne ved billedet kan ses, og begge knapper kan rammes |
| 6 | Tryk på de små knapper: vedhæft, mikrofon, menu, kryds ved billedet | Hver rammes i første forsøg med tommelfingeren |
| 7 | Skift mellem lyst og mørkt tema i en lang samtale | Al tekst kan læses, også den dæmpede |
| 8 | TalkBack til: gå fra startskærm til et sendt spørgsmål | Hver knap har et navn, og svaret læses op |
| 9 | Pc: gør vinduet smalt og så bredt igen, mens et svar skrives | Svaret fortsætter, og feltet kan altid nås |
| 10 | Pc: skaler Windows til 150 % | Som trin 2 og 4 |
| 11 | Flytilstand på telefonen midt i et svar; slå den fra igen | Appen siger, hvad der skete; intet står dobbelt, når samtalen hentes igen |

Sæt skriftstørrelse, TalkBack og skalering tilbage bagefter.

## 4. Skriv ned

SHA, model, enhed og Android-version, og for hvert trin BESTÅET, FEJL eller IKKE PRØVET. Et trin, der blev sprunget
over, er ikke bestået. Ved FEJL: skærmen, hvad du gjorde, og hvad der stod.

**Stop, og skriv det på #2275,** hvis en person svarer, efter `person fra`; hvis et svar mærket som riggens viser sig at
komme fra skyen; eller hvis noget, du har skrevet, forsvinder.

## Det, prøven ikke afgør

- **Kriterium 3, at en opgave kan fortsættes på en anden enhed (U3),** er ikke med: værktøjer er slået fra her.
- **Kornmod** viser, at modellen fulgte Frejas tekst. Det er et mærke, ikke et bevis for, hvem riggen har valgt; det
  siger riggen selv i prompten.
- **Kandidatens fulde kvalifikation** er en prøve for sig.
- **Skyen.** Når en sky-model er valgt, er det ikke den samme prøve: en talt tur sender kun de talte ord, efter valget
  af 26/10.
- **Hvem der svarede**, er ikke vist i apperne endnu. Derfor mærket.
- **En persons egen stemme** kræver en stemmepakke fra VoiceRig; Freja har ingen.
- **Appernes to standardtekster** er ikke ens (Androids har flere eksempler). Små forskelle mellem telefon og pc i
  afsnit 1, trin 1, er derfor ventet og er U4-P3.
