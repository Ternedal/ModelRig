# RIGDAG — første brugbare Unified-udgave

Én rækkefølge for dagen. Den peger på de prøver, der findes, og gentager dem ikke. Kriterierne er de fire i
[#2264, 30/12](https://github.com/Ternedal/ModelRig/issues/2264#issuecomment-8235593237).

> **Ikke kørt på riggen.** Alt her er **[repo]**: kittet er bygget og læst i CI, og kontrollen har bygget, startet og
> stoppet prøven på en Windows-maskine i CI, uden model og telefon. En grøn kontrol siger, at prøven kan begynde. Den er
> ikke et bevis, og ingen gate læser den.

**Dagen kan først lægges fast, når** der står én fuld SHA på #2275, som er reviewet og grøn og har begge prøver med:
`docs/RIGDAG_HUKOMMELSE.md` og Experience' `RIGDAG_SAMME_KALIV.md` (#2813). Den sidste var ikke på `main`, da dette
blev skrevet. Mangler den i checkouten, er dens trin IKKE PRØVET.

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

Når kørslen er grøn på GitHub, hentes kittet, og riggen ses efter. Samme vindue:

```powershell
& {
  $ErrorActionPreference = "Stop"
  $Navn = "kaliv-trial-kit-$Sha"
  $Svar = gh api "repos/Ternedal/ModelRig/actions/artifacts?name=$Navn&per_page=100" | ConvertFrom-Json
  $Id = $null
  foreach ($A in @($Svar.artifacts | Where-Object { -not $_.expired } | Sort-Object created_at -Descending)) {
    $Run = gh api "repos/Ternedal/ModelRig/actions/runs/$($A.workflow_run.id)" | ConvertFrom-Json
    if ($Run.path -eq ".github/workflows/trial-kit.yml" -and $Run.conclusion -eq "success" -and
        $Run.event -eq "workflow_dispatch" -and $Run.head_branch -eq "main") { $Id = $Run.id; break }
  }
  if (-not $Id) { throw "der er ikke et faerdigt, groent kit for $Sha endnu" }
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

## 2. På dagen

**Dine egne samtaler holdes helt udenfor.** Prøven ændrer parring og indstillinger i apperne, og at lægge den gamle
udgave tilbage gendanner dem ikke. Derfor:

- **Telefon og tablet:** en enhed uden din daglige Kaliv. Installér ikke oven i den, og afinstallér den ikke. Har du
  ingen anden enhed, er telefonens trin IKKE PRØVET.
- **Pc:** luk den daglige Kaliv. Prøvens app startes med sin egen mappe til data.

Sæt testtelefonen til, og kør `ready` igen. Fortsæt kun, når der står "Klar til prøven." Telefonen:

```powershell
& {
  $ErrorActionPreference = "Stop"
  $Apk = @(Get-ChildItem "$Dag\kit" -Filter *.apk)
  if ($Apk.Count -ne 1) { throw "der er ikke netop en APK i kittet" }
  $Apps = @(adb shell pm list packages)
  if ($LASTEXITCODE -ne 0) { throw "telefonen svarer ikke" }
  $Apps = @($Apps | ForEach-Object { $_.Trim() })
  if ($Apps -notcontains "package:android") { throw "telefonen svarer ikke, hvilke apps den har" }
  if ($Apps -contains "package:dk.ternedal.modelrig") { throw "telefonen har Kaliv i forvejen: brug en anden enhed" }
  adb install $Apk[0].FullName
  if ($LASTEXITCODE -ne 0) { throw "telefonen tog ikke imod appen" }
}
```

Pc'en. Samme blok bruges, hver gang prøvens app skal startes:

```powershell
& {
  $ErrorActionPreference = "Stop"
  $Jar = @(Get-ChildItem "$Dag\kit" -Filter *.jar)
  if ($Jar.Count -ne 1) { throw "der er ikke netop en jar-fil i kittet" }
  $Pc = "$Dag\pc"
  New-Item -ItemType Directory -Force $Pc | Out-Null
  Get-ChildItem Env: | Where-Object Name -match '^(MODELRIG|KALIV|ALVA)_' | ForEach-Object { Remove-Item "Env:$($_.Name)" }
  java "-Duser.home=$Pc" -jar $Jar[0].FullName
}
```

Første gang skal appen være **tom og ikke parret**. Ser du en af dine egne samtaler, så luk den og stop.

| # | Prøve | Kriterium | Hvor |
|---|---|---|---|
| 1 | Start prøvens rig, og par telefon og pc | | `docs/RIGDAG_HUKOMMELSE.md`, afsnit 0. Brug `$Dag\python\Scripts\python.exe` som Python |
| 2 | Husk, brug, ret og glem. Samtaler på tværs, adgang, sletning og backup | 1, 2 | Samme side, afsnit 1, fra øverst til nederst |
| 3 | Når noget går i stykker | 1, 2 | Samme side, afsnit 2 |
| 4 | Samme Kaliv på skrift og i tale | 3 | `RIGDAG_SAMME_KALIV.md`, afsnit 1 og 2 |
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

Prøven skriver kun i sin egen mappe og ændrer ikke riggens data. Den daglige telefon og pc-app er ikke rørt. Når
resultatet er skrevet ned, fjernes worktree'et med `git -C $Repo worktree remove "$Dag\kode"`, og resten af `$Dag` kan slettes.
