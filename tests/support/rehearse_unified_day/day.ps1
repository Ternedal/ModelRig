# The day of docs/RIGDAG_UNIFIED.md, run on a Windows machine before anybody gives a day to it.
#
# The PowerShell blocks are taken from the page as they stand and run in the order of the day, with the kit that
# this run has just built. PLAYED here: GitHub's answers about the kit, the list of models in Ollama, and the
# tablet. REAL: the checkout, Python and its packages, the kit, the trial and its processes, speech on the
# processor with a small model, the Windows app, and the clean-up.
#
# It is no evidence for the rig. What it cannot show: a graphics card, a model's answers, a real tablet, the
# question from Windows Firewall, and that somebody can order the kit by hand.
#
#   pwsh -File tests/support/rehearse_unified_day/day.ps1 -KitSha <full SHA> -Fetched <folder with the kit>
param(
  [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{40}$')][string]$KitSha,
  [Parameter(Mandatory)][string]$Fetched
)
if (-not $env:GITHUB_ACTIONS) { Write-Host "This is for a machine that is thrown away afterwards. Use the page itself on the rig."; exit 2 }
$ErrorActionPreference = "Continue"
$script:Wrong = @()
function Say($t) { Write-Host "`n######## $t" }
function Want($ok, $t) { Write-Host "$(if ($ok) {'PASS'} else {'FAIL'}) $t"; if (-not $ok) { $script:Wrong += $t } }
# A block that stops by itself stops the day too, as it would on the rig.
trap { Write-Host "FAIL the day stopped: $_`n`n===== REHEARSAL: stopped ====="; exit 1 }
$Here = $PSScriptRoot
$Root = (Resolve-Path "$Here\..\..\..").Path
$Fetched = (Resolve-Path $Fetched).Path
$Text = [IO.File]::ReadAllText("$Root\docs\RIGDAG_UNIFIED.md").Replace("`r`n", "`n")
$Blocks = @([regex]::Matches($Text, '(?s)```powershell\n(.*?)```') | ForEach-Object { $_.Groups[1].Value })
Want ($Blocks.Count -eq 4) "the page has four blocks ($($Blocks.Count))"

# GitHub, as it answers when the kit was ordered by hand and is done. Anything else the page asks is a fault.
$script:Asked = @()
function gh {
  $x = "$args"; $script:Asked += $x; $global:LASTEXITCODE = 0
  if ($x -eq "workflow run trial-kit.yml -R Ternedal/ModelRig --ref main -f sha=$KitSha") { return }
  if ($x -eq "api repos/Ternedal/ModelRig/actions/artifacts?name=kaliv-trial-kit-$KitSha&per_page=100") {
    return '{"artifacts":[{"expired":false,"created_at":"2027-01-01T00:00:00Z","workflow_run":{"id":1}}]}'
  }
  if ($x -eq "api repos/Ternedal/ModelRig/actions/runs/1") {
    return '{"id":1,"path":".github/workflows/trial-kit.yml","conclusion":"success","event":"workflow_dispatch","head_branch":"main"}'
  }
  if ($x -eq "run download 1 -R Ternedal/ModelRig -n kaliv-trial-kit-$KitSha -D $Dag\kit") { Copy-Item -Recurse $Fetched "$Dag\kit"; return }
  Write-Host "gh was asked something it does not know: $x"; $global:LASTEXITCODE = 1
}
$Play = "$env:RUNNER_TEMP\play"; New-Item -ItemType Directory $Play | Out-Null
Copy-Item "$Here\adb.py" $Play
Set-Content "$Play\adb.cmd" "@python `"%~dp0adb.py`" %*"
$env:PATH = "$Play;$env:PATH"
$Ollama = Start-Process python -PassThru -WindowStyle Hidden -ArgumentList "$Here\ollama.py"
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
Write-Host $Out
Want ((Get-ChildItem "$Dag\kit").Count -eq 3) "the kit is fetched"
Want ("$PWD" -eq "$Dag\kode") "the window stands in the checkout"
Want (([regex]::Matches($Out, '(?m)^MANGLER')).Count -eq 1 -and $Out -match 'MANGLER Prøven kan starte: .*Piper voice') "only the voice file is missing, and it says so"

Say "3. the voice, as the message says"
$Voices = "$HOME\.kaliv\piper-voices"
Push-Location $Voices
& $Py -m piper_tts.download_voices da_DK-talesyntese-medium
Want (Test-Path "da_DK-talesyntese-medium.onnx") "the message's own command fetches the voice"
Pop-Location
$Out = & $Py -I scripts\trial_kit.py ready --sha $Sha --model $Model --kit "$Dag\kit" --documents --speech 2>&1 | Out-String
Write-Host $Out
Want ($Out -match 'MANGLER Prøven kan starte: .*(ASR|CUDA|cublas)') "now it is the recogniser, which wants a card this machine has not"
# Real speech by the same code, on the processor and with the small model.
$env:PYTHONPATH = "$Dag\kode\worker"; $env:KALIV_ASR_DEVICE = "cpu"; $env:KALIV_ASR_MODEL = "small"; $env:PYTHONUTF8 = "1"
Set-Content "$Play\speak.py" "import importlib.util,sys`ns=importlib.util.spec_from_file_location('k',sys.argv[1]);k=importlib.util.module_from_spec(s);s.loader.exec_module(k)`nsys.argv=['x',sys.argv[2]]`nexec(k.SPEAK)"
$Out = & $Py "$Play\speak.py" "$Dag\kode\scripts\trial_kit.py" "$Play\tale.wav" 2>&1 | Out-String
Write-Host $Out
Want ($Out -match '(?m)^HEARD .*\w') "real speech is said and heard by the worker's own functions"
Remove-Item Env:PYTHONPATH, Env:KALIV_ASR_DEVICE, Env:KALIV_ASR_MODEL, Env:PYTHONUTF8

Say "4. ready, without documents and speech"
$Out = & $Py -I scripts\trial_kit.py ready --sha $Sha --model $Model --kit "$Dag\kit" 2>&1 | Out-String
Write-Host $Out
Want ($LASTEXITCODE -eq 0 -and $Out -match 'Klar til prøven\.') "Klar til prøven"

Say "5. the app on the tablet"
$Out = . ([scriptblock]::Create($Blocks[2])) 2>&1 | Out-String
Write-Host $Out
Want ($Out -match 'Prøvens app er på enheden') "installed"
$Out = . ([scriptblock]::Create($Blocks[2])) 2>&1 | Out-String
Write-Host $Out
Want ($Out -match 'STOP: .*i forvejen') "a second time is refused"

Say "6. the trial itself, to its prompt"
$Out = "enheder`npar`nsamtaler`ngenstart`nbackup`nstop`n" | & $Py -I scripts\personal_memory_trial.py --sha $Sha --model $Model 2>&1 | Out-String
Write-Host $Out
Want ($LASTEXITCODE -eq 0 -and $Out -match 'Kode: ' -and $Out -match 'det er hele backuppen') "the trial starts, gives a code, restarts, takes a backup and stops"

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
git -C $Repo worktree remove "$Dag\kode"
Want ($LASTEXITCODE -eq 0 -and -not (Test-Path "$Dag\kode")) "the worktree is removed"
Remove-Item -Recurse -Force $Dag
Want (-not (Test-Path $Dag)) "the rest is deleted"
Want (-not (git -C $Repo status --porcelain)) "the checkout it came from is as it was"
Stop-Process -Id $Ollama.Id -Force
Write-Host "`n===== REHEARSAL: $($script:Wrong.Count) wrong ====="
$script:Wrong | ForEach-Object { Write-Host "  $_" }
exit $(if ($script:Wrong.Count) { 1 } else { 0 })
