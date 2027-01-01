$ErrorActionPreference = "Continue"
$script:Wrong = @()
function Say($t) { Write-Host "`n######## $t" }
function Want($ok, $t) { Write-Host "$(if ($ok) {'PASS'} else {'FAIL'}) $t"; if (-not $ok) { $script:Wrong += $t } }
$Here = "$env:GITHUB_WORKSPACE\rehearsal"
$Kit = "53149511174"; $KitSha = "c6dfeb5393869b3b807ead8749cd8d5cd76bb970"   # the last kit that was built; same tree as main
$Text = [IO.File]::ReadAllText("$env:GITHUB_WORKSPACE\docs\RIGDAG_UNIFIED.md").Replace("`r`n", "`n")
$Blocks = @([regex]::Matches($Text, '(?s)```powershell\n(.*?)```') | ForEach-Object { $_.Groups[1].Value })
Want ($Blocks.Count -eq 4) "the page has four blocks ($($Blocks.Count))"

# Played: gh's answer about who started the build, a tablet, Ollama.
$Gh = (Get-Command gh -CommandType Application | Select-Object -First 1).Source
function gh {
  $x = "$args"
  if ($x -like "workflow run *") { Write-Host "gh $x"; $global:LASTEXITCODE = 0 }
  elseif ($x -like "api *actions/runs/*") { (& $Gh @args) -replace '"event":\s*"pull_request"', '"event":"workflow_dispatch"' -replace '"head_branch":\s*"feat/trial-kit-from-one-sha"', '"head_branch":"main"' }
  else { & $Gh @args }
}
$Play = "$env:RUNNER_TEMP\play"; New-Item -ItemType Directory $Play | Out-Null
Copy-Item "$Here\adb.py" $Play
Set-Content "$Play\adb.cmd" "@python `"%~dp0adb.py`" %*"
$env:PATH = "$Play;$env:PATH"
$Ollama = Start-Process python -PassThru -WindowStyle Hidden -ArgumentList "$Here\ollama.py"
Start-Sleep 2

Say "1. the day before, first block"
$b = $Blocks[0].Replace('<hele SHA>', $KitSha).Replace('<en model fra ollama list>', 'played:7b').Replace('C:\Users\an001\Desktop\ModelRig-git', $env:GITHUB_WORKSPACE)
. ([scriptblock]::Create($b))
Want (Test-Path "$Dag\kode\scripts\trial_kit.py") "checkout"
Want (Test-Path "$Dag\python\Scripts\python.exe") "python"
$Py = "$Dag\python\Scripts\python.exe"

Say "2. the day before, second block (no voice on this machine)"
$Out = . ([scriptblock]::Create($Blocks[1])) 2>&1 | Tee-Object -Variable Seen | Out-String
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
$Out = "enheder`npar`nsamtaler`nbackup`nstop`n" | & $Py -I scripts\personal_memory_trial.py --sha $Sha --model $Model 2>&1 | Out-String
Write-Host $Out
Want ($LASTEXITCODE -eq 0 -and $Out -match 'Kode: ') "the trial starts, gives a code and stops"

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
cd $env:GITHUB_WORKSPACE
git -C $Repo worktree remove "$Dag\kode"
Want ($LASTEXITCODE -eq 0 -and -not (Test-Path "$Dag\kode")) "the worktree is removed"
Remove-Item -Recurse -Force $Dag
Want (-not (Test-Path $Dag)) "the rest is deleted"
Want (-not (git -C $Repo status --porcelain)) "the checkout it came from is as it was"
Stop-Process -Id $Ollama.Id -Force
Write-Host "`n===== REHEARSAL: $($script:Wrong.Count) wrong ====="
$script:Wrong | ForEach-Object { Write-Host "  $_" }
exit $(if ($script:Wrong.Count) { 1 } else { 0 })
