# Person Profile — den fælles kontrakt (#752)

ModelRig/Kaliv understøtter flere personer samtidig. Hver person har én
stabil identitet og versionsstyrede **body**-, **voice**- og
**personality**-komponenter under sig.

## Den ene regel: atomisk person-aktivering

Body, voice og personality aktiveres **aldrig** uafhængigt.

Komponentrevisioner er kandidater. Det eneste, der kan være aktivt, er en
godkendt **Person Revision** — en konkret tripel:

    person-r0007 = body-r0003 + voice-r0002 + personality-r0005

En ny komponentrevision ændrer intet ved den aktive person. En Person
Revision kan kun oprettes, når et compatibility-review eksplicit har
bekræftet alle fire checks:

- `body_voice` — body ↔ voice matcher,
- `voice_personality` — voice ↔ personality matcher,
- `body_personality` — body ↔ personality matcher,
- `overall` — samlet sammenhæng.

Virker stemmen for ung til kroppen, bliver kombinationen ikke aktiv; der
laves en ny kandidat først. Godkendte Person Revisions er uforanderlige —
den eneste vej til en anden tripel er en ny revision med sit eget review.

## Identitet

Stabilt `person_id`: `person-<32 lowercase hex>`.

`bodyid-*`, VoiceRig voice-id, Stash performer-id og display name er
komponent-/kilde-identiteter og bruges **ikke** som personens stabile id.
Revisioner navngives `body-rNNNN`, `voice-rNNNN`, `personality-rNNNN`
og `person-rNNNN` pr. person.

## Ejerskab

ModelRig ejer personality/persona-execution og runtime-siden: ved valg af
person anvendes **samme aktive Person Revision** til alle tre bindings.
BodyRig og VoiceRig ejer artefakterne bag `bodyid-*` og voice-id'er;
registret refererer til dem, det indeholder dem ikke.

Personality-revisioner bærer mindst: `system_instructions`,
`default_language`, valgfri `style_notes` og `feedback`.

## API (worker `/persons`, backend `/api/v1/persons` bag device-token)

| Metode | Sti | Effekt |
|---|---|---|
| GET | `/persons` | liste + `selected_person_id` |
| POST | `/persons` | opret person (`display_name`) |
| GET | `/persons/{id}` | én person med alle revisioner |
| POST | `/persons/{id}/body-revisions` | ny body-kandidat (`source_id`, `note`) |
| POST | `/persons/{id}/voice-revisions` | ny voice-kandidat (`source_id`, `note`) |
| POST | `/persons/{id}/personality-revisions` | ny personality-kandidat |
| POST | `/persons/{id}/person-revisions` | ny Person Revision — kræver fuldt `review` + `reviewer` |
| POST | `/persons/{id}/activate` | sæt `active_person_revision` — **eneste aktiveringsrute** |
| POST | `/persons/select` | vælg person for runtime |
| GET | `/persons/active` | valgt person + opløste bindings fra dens aktive revision |

Der findes ingen rute, der aktiverer én komponent alene. Det er en del af
kontrakten og bindes af `tests/worker_person_registry.py`, som læser
routerens ruteinventar.

## Opret den første person

På riggen, mod workeren på loopback (intet token nødvendigt):

    python scripts\person_create.py --name Kaliv ^
        --instructions "Du er Kaliv, en rolig og præcis assistent." ^
        --language dansk --style "korte svar" --reviewed --reviewer Anders

Scriptet opretter identiteten, tre komponent-kandidater (`--body-source` /
`--voice-source`, default `unbound` indtil BodyRig/VoiceRig leverer id'er),
én Person Revision, aktiverer den og vælger personen. `--reviewed` er din
erklæring om de fire compatibility-checks — uden det nægter scriptet.
Fra næste besked i chatten svarer hun. Skift tilbage: vælg en anden
person i **Personer**, eller lad `selected_person_id` stå tomt.

Når krop og stemme findes, bindes de med `scripts\person_bind.py --person …
--body bodyid-… --voice navn.mrvoice --reviewed --reviewer …` — som en NY
reviewet revision; den aktive rettes aldrig.

## Persistens

Ét JSON-dokument (`modelrig-person-registry/v1`), skrevet atomisk.
Sti: `KALIV_PERSONS_STORE` (default `persons-registry.json` i riggens
datamappe, sammen med resten). Det er ét og samme sted for worker, backup og
værktøjer, uanset hvor de startes fra. Hver ændring tager låsen ved siden af
filen og læser den først på ny, så en gendannelse ikke kan skrives over af en
worker, der stadig kører.

Før lå filen i den mappe, workeren blev startet fra. Når den nye starter:

| Hvad der findes | Hvad der sker |
|---|---|
| En fil i den mappe, den startes fra, og ingen i datamappen | Den flyttes til datamappen, og den gamle får navnet `persons-registry.json.moved-to-the-data-root`. Kan den gamle ikke få det navn, starter workeren ikke |
| Ingen dér, men en i en anden kendt mappe (checkoutet, hjemmemappen, `Desktop` og de ModelRig-mapper, der plejer at ligge der) | Workeren starter ikke, og siger hvor. Kør `python -m app.migrate_data --apply` |
| En i datamappen og en anden et af de steder | Den i datamappen bruges og erstattes aldrig. Den gamle røres ikke, og det står i loggen ved hver start. Er der før flyttet personer fra netop den mappe, starter workeren ikke; se nedenfor |
| Ingen i datamappen, og en af de kendte mapper eller datamappen selv kan ikke undersøges (ingen adgang, et link til ingenting, et drev der er væk) | Workeren starter ikke, og siger hvor. Giv adgang, og start igen. En backup siger, at personerne mangler i den, eller bliver ikke lavet |

Den starter ikke, fordi den ellers ville sige, at der ingen personer er, og lade
nye blive lavet ved siden af. `app.migrate_data` vælger aldrig mellem filer, der
er forskellige: den viser dem som `CONFLICT`. Med `--keep` beholder den gamle
sit navn, og en ældre version, der startes dér, går videre med den; kør igen
uden `--keep` for at gøre en ende på det.

**Stop den ældre version, før du flytter.** Den kender ikke låsen og kan gemme
imens. Intet slettes: den gamle fil får et andet navn. Før der sker noget, skrives
det i datamappen, hvor der flyttes fra (`persons-registry.json.moved-from`), og det
bliver stående. Flytningen er kun færdig, så længe der ikke ligger et register i den
gamle mappe. Gør der det, eller blev flytningen afbrudt:

- prøver næste start selv at gøre den færdig, uanset hvor den startes fra. Kan den
  ikke det, starter workeren ikke;
- slutter `app.migrate_data` med en fejl;
- siger en backup, at den ikke har alle personer, og slutter med en fejl.

Det gælder også, hvis en ældre version gemmer i den gamle mappe længe efter. Så er
der to, der er forskellige (`CONFLICT`), og kun du kan vælge:

| Den rigtige er | Gør sådan |
|---|---|
| Den i den gamle mappe | Flyt den i datamappen væk, og kør `app.migrate_data --apply` |
| Den i datamappen | Flyt den i den gamle mappe væk, og kør `app.migrate_data --apply`. Siger den, at der ikke er noget at finde i den gamle mappe, så kontrollér, at mappen er den rigtige og ikke et drev, der er væk, og kør `app.migrate_data --apply --settled` |

Slår en flytning fejl, fordi noget er låst eller ikke kan skrives, husker
datamappen stadig, hvor personerne er. Den husker det ikke, hvis selve
notatet ikke kunne skrives, eller hvis en anden flytning eller en backup var i
gang og holdt på låsen. Så afvises starten; prøv igen fra samme mappe.

Når flytningen er færdig, kan den gamle mappe slettes. Sletter du den før, skal det
også afsluttes med `--settled`. Kun en flytning ad gangen; en anden bliver afvist.

En fil i en mappe, ingen kender, bliver ikke fundet.

**Tilbage til en ældre version:** sæt `KALIV_PERSONS_STORE` til hele stien til
filen i datamappen, *før* den startes. Ellers finder den ingen personer, og dem,
der laves i den, bliver en fil nummer to. Variablen kan blive stående i den nye.

Stien må gerne være et link, og alle bruger så den samme fil bag det. Peger
linket på ingenting, starter workeren ikke. Har filen mere end ét navn (et hårdt
link), kan personerne læses, men ikke ændres eller gendannes, før der kun er ét:
ellers ville de to navne blive til to registre. Loggen siger det ved starten, og
hvad de andre navne i mappen er. Kaliv sletter dem ikke selv; et, der hedder
`.persons-registry.json-` og nogle tilfældige tegn, kan være efterladt af en
flytning, der blev afbrudt. Et register, der er der, men ikke kan læses, eller
som mangler noget, der skal stå i det, giver `503` og ikke "ingen personer", og
der skrives ikke i det. Peger en udgave på noget, der ikke er der, kan
listen stadig hentes; mangler der felter i en udgave, kan den som regel ikke. Chatten går videre uden personen, som før.

Registret er med i riggens backup. En backup lavet af denne version eller en
senere kan ikke gendannes af en ældre, der ikke kender filen: den afviser. En
persons krop og stemme (BodyRig- og VoiceRig-filer) er ikke i backuppen.

## Status

- Registry, API og kontrakttests: landet (worker).
- Backend-forwarding `/api/v1/persons` bag device-token: landet. Lukket
  allowlist af under-ruter; ugyldige id'er og ukendte handlinger afvises
  FØR workeren nås; kræver loopback-worker.
- Runtime-binding: gælder for `tools/chat` og `tools/chat/stream` (værktøjer
  slået til), for talte ture (`voice/converse/*`, U4-P1, kun når riggens egen
  model svarer), for spørgsmål til dokumenter (`rag/chat` og `rag/query`,
  U4-P2a; reglen om kun at bruge konteksten står efter personens tekst) og for
  almindelig chat uden værktøjer (`/api/v1/chat`, U4-P2b). Med en valgt person
  med aktiv revision vinder registrets personality over klientens
  `system`-tekst. Uden valgt person er adfærden uændret.
- Hvem der svarede (U4-P4): et svar fra riggens egen model bærer `person`
  (person_id, display_name, person_revision, personality_revision), når en
  valgt person svarede: `tools/chat` og `tools/chat/stream`, `voice/converse/*`
  (i strømmen på `done`), `rag/query`, og `rag/chat` på linjen
  `{"phase": "generating"}`. Personen nævnes kun, når modellen fik personens
  egen tekst. Mangler feltet, tilskrives svaret ingen person, og mere siger det
  ikke. Det sker, når
  - ingen er valgt, registret ikke kan læses, eller personen ikke har nogen
    tekst: modellen får appens egen tekst, hvis appen sendte en. En ældre app
    sender måske ingen; dokumentsvar har altid reglen om konteksten;
  - cloud svarede. En talt tur sender kun de talte ord. En tur med værktøjer
    sender stadig personens tekst, omskrevet til cloud, men nævner ingen;
  - intet blev fundet i dokumenterne: da spørges ingen model;
  - en handling blev godkendt (`tools/confirm/chat`): svaret efter den nævner
    ingen, heller ikke på riggen.
  Almindelig chat siger det i headeren `X-Kaliv-Person`
  (`<person_id>/<person_revision>`) og navnet i `X-Kaliv-Person-Name`
  (UTF-8, procentkodet som en del af en sti: `+` er et plus, ikke et
  mellemrum). Et navn over 200 tegn udelades; det forkortes ikke.
- Almindelig chat går fra backenden direkte til Ollama. Derfor henter backenden
  først personens færdige tekst hos workeren (`GET /persons/active/prompt`, som
  ikke er åben for klienter) og sætter den, hvor appens egen tekst stod, før
  hukommelsen kobles på. Kun når både workeren og Ollama er på riggen selv.
  Opslaget må højst tage 2 sekunder; resten af chatten har sine egne grænser.
  Svarer workeren ikke, kan den ikke læse registret (`503`), eller er svaret
  ikke helt, bruges appens egen tekst, og headeren er `unavailable`. Er workeren
  eller Ollama ikke på riggen, er den `not-local`. Chatten stopper ikke for det,
  men den siger det. Et svar uden headeren betyder, at der ikke er
  et register, eller at det er læst, og ingen person med en aktiv revision er
  valgt. Er registret beskadiget, også hos en anden person end den valgte, er
  headeren `unavailable`; ture med værktøjer, tale og dokumenter bruger da
  stadig den valgte person, hvis den kan læses.
- Voice-binding: landet, og den virker mod VoiceRig som den er i dag.
  Personens voice-`source_id` er VoiceRigs **`.mrvoice`-pakkenavn** (fx
  `kaliv.mrvoice`). Med en aktiv person sender workeren `voice_package` til
  `/api/tts/synthesize` — VoiceRigs eget felt — og verificerer svaret mod
  `X-VoiceRig-Package`; resultatet bærer `requested_voice_package` og
  `voice_bound` (None/True/False). Er pakken ikke installeret (404), får
  Kaliv ét forsøg med standardprofilen, og `voice_bound=false` siger det.
  `unbound` som source springer bindingen over.
- Body-binding (BodyRig) læser samme `active_bindings()`; runtime-
  integrationen er BodyRigs spor.
