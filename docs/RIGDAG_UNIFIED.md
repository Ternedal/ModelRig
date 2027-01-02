# RIGDAG — første brugbare Unified-udgave

Én rækkefølge for dagen. Den peger på de prøver, der findes, og gentager dem ikke. Kriterierne er de fire i
[#2264, 30/12](https://github.com/Ternedal/ModelRig/issues/2264#issuecomment-8235593237).

> **Ikke kørt på riggen.** Alt her er **[repo]**. Hvert kit bliver øvet, når det bygges: sidens blokke køres med det på en
> Windows-maskine i CI, fra checkout til oprydning. Model, enhed og bestillingen af kittet er efterlignet dér. En grøn
> øvelse siger kun, at den forprøve er bestået. Riggen skal stadig selv sige "Klar til prøven.", og ejerens valg gælder
> som før. Øvelsen er ikke et bevis, og ingen gate læser den.

**Der er ingen dag, før alle U1–U5 er samlet** (Anders, 1/1-2027,
[#2264](https://github.com/Ternedal/ModelRig/issues/2264#issuecomment-8286670012)). Derefter vælges én fuld SHA på
#2275. Den skal være reviewet, have grøn CI og grøn Stage B og have hver prøve med i tabellen i afsnit 2. Der skal også
være en samlet oversigt over, hvad der for hver U er vist i software, og hvad dagen skal vise. Opgaver på tværs (U3) og
tale på pc'en (U4) er endnu hverken i tabellen eller i øvelsen.

Kittet er **ikke en release**: der er intet tag og ingen updater, og releasens egne beviser skal tages på releasens
egne filer.

## 1. Dagen før

Kræver Git, `gh` (logget ind), Go 1.23, Java 21, Python, `adb` og Ollama. PowerShell 7. Et nyt worktree og et eget
Python-miljø, så hverken kampagne-checkouten eller riggens Python ændres:

```powershell
$Sha = "<hele SHA>"
$Model = "<en model fra ollama list>"
$Repo = "C:\Users\an001\Desktop\ModelRig-git"
$Dag = "C:\Rig\unified-$($Sha.Substring(0,10))"
& {
  $ErrorActionPreference = "Stop"
  if ($Sha -notmatch '^[0-9a-f]{40}$') { throw "skriv hele SHA'en" }
  if (Test-Path $Dag) { throw "$Dag findes allerede" }
  git -C $Repo fetch origin $Sha
  if ($LASTEXITCODE -ne 0) { throw "fetch fejlede" }
  git -C $Repo worktree add --detach "$Dag\kode" $Sha
  if ($LASTEXITCODE -ne 0) { throw "worktree fejlede" }
  python -m venv "$Dag\python"
  if ($LASTEXITCODE -ne 0) { throw "python-miljoeet fejlede" }
  & "$Dag\python\Scripts\python.exe" -m pip install -r "$Dag\kode\worker\requirements.txt" -r "$Dag\kode\worker\requirements-release-voice.txt"
  if ($LASTEXITCODE -ne 0) { throw "pip fejlede" }
  gh workflow run trial-kit.yml -R Ternedal/ModelRig --ref main -f sha=$Sha
  if ($LASTEXITCODE -ne 0) { throw "kittet blev ikke bestilt" }
}
```

Det tager omkring et kvarter: kittet bygges og øves. Blokken her tager kun et kit, der er øvet med godt resultat. Er
PyPI eller Hugging Face nede, bliver øvelsen rød, uden at kittet fejler noget; kør så det fejlede job igen. Når kørslen er
grøn på GitHub, hentes kittet, og riggen ses efter. Samme vindue:

```powershell
& {
  $ErrorActionPreference = "Stop"
  $Navn = "kaliv-trial-kit-$Sha"
  $Svar = gh api "repos/Ternedal/ModelRig/actions/artifacts?name=$Navn&per_page=100" | ConvertFrom-Json
  $Id = $null
  foreach ($A in @($Svar.artifacts | Where-Object { -not $_.expired } | Sort-Object created_at -Descending)) {
    $Run = gh api "repos/Ternedal/ModelRig/actions/runs/$($A.workflow_run.id)" | ConvertFrom-Json
    if ($Run.path -eq ".github/workflows/trial-kit.yml" -and $Run.conclusion -eq "success" -and
        $Run.event -eq "workflow_dispatch" -and $Run.head_branch -eq "main") {
      $Job = gh api "repos/Ternedal/ModelRig/actions/runs/$($Run.id)/jobs?per_page=100" | ConvertFrom-Json
      $Oevet = @($Job.jobs | Where-Object { $_.name -eq "rehearse-the-day" -and $_.conclusion -eq "success" })
      if ($Oevet.Count -eq 1) { $Id = $Run.id; break }
    }
  }
  if (-not $Id) { throw "der er ikke et faerdigt og oevet kit for $Sha endnu" }
  gh run download $Id -R Ternedal/ModelRig -n $Navn -D "$Dag\kit"
  if ($LASTEXITCODE -ne 0) { throw "kittet blev ikke hentet" }
  cd "$Dag\kode"
  & "$Dag\python\Scripts\python.exe" -I scripts\trial_kit.py ready --sha $Sha --model $Model --kit "$Dag\kit" --documents --speech
}
```

Hver linje siger `OK` eller `MANGLER` og hvad der skal til. Til sidst kører den selve prøven frem til dens prompt og
stopper den igen. Prøven sletter selv sin mappe; kan den ikke det, står mappen på linjen. Med `--speech` siger riggen
også en sætning og hører den igen med de samme funktioner som i prøven; første gang hentes talegenkendelsen, som
fylder flere GB. Det tager ellers et par minutter og sker kun, når checkout, pakker, model og prøvens port er i orden.
Spørger Windows Firewall, så tillad private netværk. Porte må gerne mangle dagen før, hvis appliancen kører. Den skal
være stoppet, når prøven begynder. Modellens navn skal skrives, som det står i `ollama list`, også det efter kolon:
prøven starter ikke med andet. Pakkerne til tale fylder meget; springes talen over, så udelad den anden liste og
`--speech`.

Mangler stemmen, så hent den fra den mappe, beskeden nævner, med prøvens Python:
`& "$Dag\python\Scripts\python.exe" -m piper_tts.download_voices da_DK-talesyntese-medium`.

## 2. På dagen

**Dine egne samtaler holdes helt udenfor.** Prøven ændrer parring og indstillinger i apperne, og at lægge den gamle
udgave tilbage gendanner dem ikke. Derfor:

- **Telefon eller tablet:** en enhed med Android 9 eller nyere og uden din daglige Kaliv, heller ikke i en arbejdsprofil
  eller sikker mappe. Afinstallér ikke den daglige for at komme videre. Trin, der kræver en enhed, du ikke har, er IKKE
  PRØVET.
- **Pc:** luk den daglige Kaliv. Prøvens app startes med sin egen mappe til data. Lad mappen være i fred under prøven:
  den kontrolleres lige før hver start, men ikke mens appen kører.
- **Brug kun de to kommandoer her.** De kontrollerer først og stopper, hvis noget ikke kan ses. Installér ikke med
  `adb`, og start ikke jar-filen selv.

Sæt testenheden til, og kør `ready` igen. Fortsæt kun, når der står "Klar til prøven." Læg så appen på enheden. Med en
tablet også: tag telefonen fra, sæt tabletten til, og kør samme blok.

```powershell
cd "$Dag\kode"
& "$Dag\python\Scripts\python.exe" -I scripts\trial_kit.py phone "$Dag\kit" --sha $Sha
```

Pc'en, i sit eget vindue med `$Sha` og `$Dag` sat. Samme blok bruges, hver gang prøvens app skal startes:

```powershell
cd "$Dag\kode"
& "$Dag\python\Scripts\python.exe" -I scripts\trial_kit.py pc "$Dag\kit" --sha $Sha --data "$Dag\pc"
```

Første gang skal appen være **tom og ikke parret**. Er den ikke det, så luk den og stop. Når appen først er på
testenheden, siger `ready` MANGLER til testenheden; det er, som det skal være.

| # | Prøve | Kriterium | Hvor |
|---|---|---|---|
| 1 | Start prøvens rig, og par telefon og pc | | `docs/RIGDAG_HUKOMMELSE.md`, afsnit 0. Brug `$Dag\python\Scripts\python.exe` som Python |
| 2 | Husk, brug, ret og glem. Samtaler på tværs, adgang, sletning og backup | 1, 2 | Samme side, afsnit 1, fra øverst til nederst |
| 3 | Når noget går i stykker | 1, 2 | Samme side, afsnit 2 |
| 4 | Samme Kaliv på skrift og i tale | 3 | `docs/RIGDAG_SAMME_KALIV.md`, afsnit 1 og 2 |
| 5 | Apperne i hånden på telefon, tablet og pc | 4 | Samme side, afsnit 3 |
| 6 | Skriv `stop`, og start appliancen. Testtelefonen skal ikke parres med den | | `docs/RIGDAG_HUKOMMELSE.md`, afsnit 3 |
| 7 | Det, der er ændret siden sidste release | | [Riglisten, A0](https://github.com/Ternedal/ModelRig/issues/2390#issuecomment-7836505622) |

**Stop dagen**, hvis en enhed uden adgang ser en samtale eller et minde, hvis noget slettet kommer igen, eller hvis
prøven skriver `STOPPET`. Skriv SHA og trin på #2275. Ret intet på riggen: en rettelse er en ny SHA og et nyt kit.

## 3. Det, dagen ikke viser

- **30 dage** (kriterium 2): kan ikke ses på en dag. Det er prøvet i CI med ændrede datoer.
- **Opgaver på tværs** (kriterium 3): ingen fysisk prøve endnu.
- **Ingen privat trafik til skyen** (kriterium 2): prøven bruger riggens model, men måler ikke trafikken.

## 4. Tilbage igen

Prøven ændrer ikke riggens samtaler, minder eller indstillinger; dens egne ligger i dens egen mappe. Stemmen og
talegenkendelsen er undtaget: de hentes til riggens fælles mapper og bliver liggende. Den daglige telefon og pc-app er
ikke rørt. Når resultatet er skrevet ned, fjernes worktree'et med `git -C $Repo worktree remove "$Dag\kode"`, og
resten af `$Dag` kan slettes.
