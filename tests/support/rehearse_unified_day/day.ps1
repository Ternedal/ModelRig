# The day of docs/RIGDAG_UNIFIED.md, run on a Windows machine before anybody gives a day to it.
#
# The PowerShell blocks are taken from the page as they stand and run in the order of the day, with the kit that
# this run has just built. The one command and the two paths that the page has in its text are taken from there too.
# PLAYED here: GitHub's answers about the kit, the list of models in Ollama, and the tablet. Each knows the
# questions of a good day word for word; any other is refused and is a fault, whatever the page makes of it. REAL: the checkout, Python and its packages, the kit, the trial and its processes, speech on the
# processor with a small model, the Windows app, and the clean-up.
#
# It is no evidence for the rig. What it cannot show: a graphics card, a model's answers, a real tablet, the
# question from Windows Firewall, and that somebody can order the kit by hand.
#
# What counts as a good answer stands in judge.py. The receipt is written last of all: without it there was no
# rehearsal, however this script ended.
#
#   pwsh -File tests/support/rehearse_unified_day/day.ps1 -KitSha <full SHA> -Fetched <folder with the kit> -Receipt <file>
param(
  [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{40}$')][string]$KitSha,
  [Parameter(Mandatory)][string]$Fetched,
  [Parameter(Mandatory)][string]$Receipt
)
if (-not $env:GITHUB_ACTIONS) { Write-Host "This is for a machine that is thrown away afterwards. Use the page itself on the rig."; exit 2 }
$ErrorActionPreference = "Continue"
$script:Wrong = @(); $script:Good = 0
function Say($t) { Write-Host "`n######## $t" }
function Want($ok, $t) { Write-Host "$(if ($ok) {'PASS'} else {'FAIL'}) $t"; if ($ok) { $script:Good++ } else { $script:Wrong += $t } }
function Judge($text, $t, [string[]]$as) {
  Write-Host $text
  $text | & python -X utf8 "$Here\judge.py" @as | Out-Host
  Want ($LASTEXITCODE -eq 0) $t
}
# A block that stops by itself stops the day too, as it would on the rig.
trap { Write-Host "FAIL the day stopped: $_`n`n===== REHEARSAL: stopped ====="; exit 1 }
$Here = $PSScriptRoot
$Root = (Resolve-Path "$Here\..\..\..").Path
$Fetched = (Resolve-Path $Fetched).Path
if (Test-Path $Receipt) { Write-Host "there is a receipt already: $Receipt"; exit 2 }
$Text = [IO.File]::ReadAllText("$Root\docs\RIGDAG_UNIFIED.md").Replace("`r`n", "`n")
$Blocks = @([regex]::Matches($Text, '(?s)```powershell\n(.*?)```') | ForEach-Object { $_.Groups[1].Value })
Want ($Blocks.Count -eq 4) "the page has four blocks ($($Blocks.Count))"

# What the page says outside its blocks.
function Inline($pattern) { $m = [regex]::Matches($Text, $pattern); if ($m.Count -ne 1) { throw "the page has $($m.Count) times: $pattern" }; $m[0].Groups[1].Value }
$FetchVoice = Inline '`(& "\$Dag\\python\\Scripts\\python\.exe" -m piper_tts[^`]+)`'
$RemoveTree = Inline '`(git -C \$Repo worktree remove [^`]+)`'
$ReadyLine = @($Blocks[1] -split "`n" | Where-Object { $_ -match 'trial_kit\.py ready ' })
if ($ReadyLine.Count -ne 1) { throw "the second block has $($ReadyLine.Count) ready commands" }
$Ready = $ReadyLine[0].Trim()

# GitHub, when the kit was ordered more than once. Only run 1 is right; the newer ones each have one fault.
$script:Asked = @()
$Runs = [ordered]@{
  "9" = @{ artifact = '"expired":true' }                                     # gone
  "8" = @{ conclusion = "failure"; job = "failure" }                         # the rehearsal failed
  "7" = @{ event = "pull_request" }                                          # not ordered
  "6" = @{ head_branch = "feat/x" }                                          # not main's workflow
  "5" = @{ path = ".github/workflows/other.yml" }
  "4" = @{ job = "skipped" }                                                 # green, and the rehearsal left out
  "3" = @{ job = "" }                                                        # green, from before there was a rehearsal
  "1" = @{}
}
function Of($id, $key, $good) { if ($Runs[$id].ContainsKey($key)) { $Runs[$id][$key] } else { $good } }
function gh {
  $x = "$args"; $script:Asked += $x; $global:LASTEXITCODE = 0
  if ($x -ceq "workflow run trial-kit.yml -R Ternedal/ModelRig --ref main -f sha=$KitSha") { return }
  if ($x -ceq "api repos/Ternedal/ModelRig/actions/artifacts?name=kaliv-trial-kit-$KitSha&per_page=100") {
    # not in order, as GitHub does not promise one
    $all = foreach ($id in @("1", "9", "3", "8", "4", "7", "5", "6")) { '{' + (Of $id artifact '"expired":false') + ",`"created_at`":`"2027-01-0${id}T00:00:00Z`",`"workflow_run`":{`"id`":$id}}" }
    return '{"artifacts":[' + ($all -join ",") + ']}'
  }
  if ($x -cmatch '^api repos/Ternedal/ModelRig/actions/runs/(\d)$' -and $Runs.Contains($Matches[1])) {
    $id = $Matches[1]
    return @{ id = [int]$id; path = (Of $id path ".github/workflows/trial-kit.yml"); conclusion = (Of $id conclusion "success")
              event = (Of $id event "workflow_dispatch"); head_branch = (Of $id head_branch "main") } | ConvertTo-Json
  }
  if ($x -cmatch '^api repos/Ternedal/ModelRig/actions/runs/(\d)/jobs\?per_page=100$' -and $Runs.Contains($Matches[1])) {
    $job = Of $Matches[1] job "success"
    $jobs = @(@{ name = "kit"; conclusion = "success" }) + @(if ($job) { @{ name = "rehearse-the-day"; conclusion = $job } })
    return @{ jobs = $jobs } | ConvertTo-Json -Depth 4
  }
  if ($x -ceq "run download 1 -R Ternedal/ModelRig -n kaliv-trial-kit-$KitSha -D $Dag\kit") { Copy-Item -Recurse $Fetched "$Dag\kit"; return }
  Add-Content "$Play\unknown.txt" "gh: $x"; $global:LASTEXITCODE = 1
}
$Play = "$env:RUNNER_TEMP\play"; New-Item -ItemType Directory $Play | Out-Null
Copy-Item "$Here\adb.py", "$Here\ollama.py" $Play
Set-Content "$Play\adb.cmd" "@python `"%~dp0adb.py`" %*"
$env:PATH = "$Play;$env:PATH"
$Ollama = Start-Process python -PassThru -WindowStyle Hidden -ArgumentList "-X utf8 $Play\ollama.py 11434"
Start-Sleep 2
# The rig's own clone, with an origin to fetch from. Here both are on this machine, so no token is needed.
git -C $Root config uploadpack.allowAnySHA1InWant true
git clone --quiet --no-checkout $Root "$env:RUNNER_TEMP\rig"
git -C "$env:RUNNER_TEMP\rig" checkout --quiet --detach
Want ($LASTEXITCODE -eq 0) "a clone to stand for the rig's"

Say "1. the day before, first block"
foreach ($hole in '<hele SHA>', '<en model fra ollama list>', 'C:\Users\an001\Desktop\ModelRig-git') {
  Want ($Blocks[0].Contains($hole)) "the page has the place for $hole"
}
$b = $Blocks[0].Replace('<hele SHA>', $KitSha).Replace('<en model fra ollama list>', 'played:7b').Replace('C:\Users\an001\Desktop\ModelRig-git', "$env:RUNNER_TEMP\rig")
. ([scriptblock]::Create($b))
Want (Test-Path "$Dag\kode\scripts\trial_kit.py") "checkout"
Want (Test-Path "$Dag\python\Scripts\python.exe") "python"
Want ($script:Asked.Count -eq 1) "the kit is ordered once"
$Py = "$Dag\python\Scripts\python.exe"

Say "2. the day before, second block (no voice on this machine)"
$Out = . ([scriptblock]::Create($Blocks[1])) 2>&1 | Out-String
Want ((Get-ChildItem "$Dag\kit").Count -eq 3) "the kit is fetched"
Want ("$PWD" -eq "$Dag\kode") "the window stands in the checkout"
Judge $Out "all is there but the voice" @("ready", "--documents", "--speech", "--lacks", "Prøven kan starte=no-voice")
$Voices = [regex]::Match($Out, '\(run from (.+?), or set ').Groups[1].Value
Want ($Voices -and (Test-Path $Voices)) "it says from which folder the voice is fetched: $Voices"

Say "2b. the same command when the documents' model is not there"
New-Item -ItemType File "$Play\no-embedder" | Out-Null
$Out = . ([scriptblock]::Create($Ready)) 2>&1 | Out-String
Judge $Out "it is missed" @("ready", "--documents", "--speech", "--lacks", "Modellen til dokumenter=no-embedder", "--lacks", "Prøven kan starte=no-voice")
Remove-Item "$Play\no-embedder"

Say "3. the voice, as the page and the message say"
Push-Location $Voices
. ([scriptblock]::Create($FetchVoice))
Want (Test-Path "da_DK-talesyntese-medium.onnx") "the page's command fetches the voice"
Pop-Location
$Out = . ([scriptblock]::Create($Ready)) 2>&1 | Out-String
Judge $Out "now all is there but a graphics card" @("ready", "--documents", "--speech", "--lacks", "Prøven kan starte=no-card")
# Real speech by the same code, on the processor and with the small model.
$env:PYTHONPATH = "$Dag\kode\worker"; $env:KALIV_ASR_DEVICE = "cpu"; $env:KALIV_ASR_MODEL = "small"; $env:PYTHONUTF8 = "1"
Set-Content "$Play\speak.py" "import importlib.util,sys`ns=importlib.util.spec_from_file_location('k',sys.argv[1]);k=importlib.util.module_from_spec(s);s.loader.exec_module(k)`nsys.argv=['x',sys.argv[2]]`nexec(k.SPEAK)"
$Out = & $Py "$Play\speak.py" "$Dag\kode\scripts\trial_kit.py" "$Play\tale.wav" 2>&1 | Out-String
$Code = $LASTEXITCODE
Want ($Code -eq 0) "speaking ends well"
Judge $Out "real speech is said and heard by the worker's own functions" @("speech")
Remove-Item Env:PYTHONPATH, Env:KALIV_ASR_DEVICE, Env:KALIV_ASR_MODEL, Env:PYTHONUTF8

Say "4. ready, without documents and speech"
$Out = . ([scriptblock]::Create($Ready.Replace(" --documents", "").Replace(" --speech", ""))) 2>&1 | Out-String
Want ($LASTEXITCODE -eq 0) "ready ends well"
Judge $Out "Klar til prøven" @("ready")

Say "5. the app on the tablet"
$Out = . ([scriptblock]::Create($Blocks[2])) 2>&1 | Out-String
Write-Host $Out
Want ($Out -match 'Prøvens app er på enheden') "installed"
$Out = . ([scriptblock]::Create($Blocks[2])) 2>&1 | Out-String
Write-Host $Out
Want ($Out -match 'STOP: .*i forvejen') "a second time is refused"

Say "6. the trial itself, to its prompt"
$Out = "enheder`npar`nsamtaler`ngenstart`nbackup`nstop`n" | & $Py -I scripts\personal_memory_trial.py --sha $Sha --model $Model 2>&1 | Out-String
Want ($LASTEXITCODE -eq 0) "the trial ends well"
Judge $Out "the trial answers each word as it should, and stops" @("trial")

Say "7. the app on the PC"
Set-Content "$Play\pc.ps1" ("`$Sha = '$Sha'; `$Dag = '$Dag'`n" + $Blocks[3])
$App = Start-Process pwsh -PassThru -NoNewWindow -ArgumentList "-NoProfile -File $Play\pc.ps1"
$Until = (Get-Date).AddSeconds(90)
while (-not (Test-Path "$Dag\pc\.modelrig\modelrig.db") -and -not $App.HasExited -and (Get-Date) -lt $Until) { Start-Sleep 1 }
Start-Sleep 8
Want (-not $App.HasExited -and (Test-Path "$Dag\pc\.modelrig\modelrig.db")) "the app is open, on its own data"
Want (-not (Test-Path "$HOME\.modelrig")) "nothing in the daily home"
taskkill /PID $App.Id /T /F | Out-Null
Start-Sleep 3

Say "8. back again"
cd $Root
. ([scriptblock]::Create($RemoveTree))
Want ($LASTEXITCODE -eq 0 -and -not (Test-Path "$Dag\kode")) "the worktree is removed"
Remove-Item -Recurse -Force $Dag
Want (-not (Test-Path $Dag)) "the rest is deleted"
Want (-not (git -C $Repo status --porcelain)) "the checkout it came from is as it was"
Stop-Process -Id $Ollama.Id -Force
Want (-not (Test-Path "$Play\unknown.txt")) "nobody was asked anything they do not know $(if (Test-Path "$Play\unknown.txt") { Get-Content "$Play\unknown.txt" -Raw })"
Write-Host "`n===== REHEARSAL: $($script:Wrong.Count) wrong ====="
$script:Wrong | ForEach-Object { Write-Host "  $_" }
if ($script:Wrong.Count) { exit 1 }
@{ rehearsed = $KitSha; good = $script:Good; wrong = 0 } | ConvertTo-Json -Compress | Set-Content $Receipt
exit 0
