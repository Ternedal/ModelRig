# RIGDAG — personlig hukommelse på telefon og pc (U2-M1d, #2655)

Køreplan for den fysiske prøve: husk på telefonen, brug det på pc'en, genstart, ret, glem, tag adgangen
tilbage. Reglerne står i [UNIFIED_U2_PERSONAL_MEMORY.md](system/UNIFIED_U2_PERSONAL_MEMORY.md).

> **Status 26/12-2026: ikke kørt på riggen.** Alle blokke er **[repo]**: udledt af koden, ikke prøvet på
> Windows. Samme rejse er grøn gennem den rigtige backend og worker på Linux med en efterlignet Ollama
> (`tests/backend_personal_memory_journey.py`). Den viser hverken, hvad en rigtig model finder på at huske,
> eller hvad telefonen viser.

**Hvornår:** først efter 2.0.23 er kvalificeret, og når rig-delen og appene er på samme SHA. Ikke mens en
V1-gate eller soaken kører: portene 8080 og 8099 er de samme. **Kun opdigtede oplysninger.** Prøven tænder
ikke for hukommelsen på den rigtige rig og er ikke en aktivering.

## 0. Forbered

**0.1 Egen mappe.** Prøven får sin egen database og sine egne parringer, så riggens rigtige data ikke røres.
Stop appliancen først. I et nyt PowerShell-vindue, i et checkout af den SHA, der skal prøves:

```powershell
$Repo = "<checkout>"; Set-Location $Repo; git rev-parse HEAD; git status --short
$T = "C:\Rig\hukommelse-test"; New-Item -ItemType Directory -Force $T | Out-Null
go build -C backend -trimpath -o modelrig-server.exe .\cmd\modelrig-server
ollama list; python -c "import uvicorn, fastapi; print('python ok')"
```

**0.2 Modellen, der foreslår, hvad der skal huskes,** er workerens `MODELRIG_GEN_MODEL`, ikke den, du chatter
med. Er den ikke hentet, bliver intet husket, og chatten siger det ikke. Brug samme model begge steder, ellers
skal Ollama skifte model efter hvert svar.

**0.3 Start** (vindue A). Alle syv kontakter skal være der; de er slukket som standard.

```powershell
$env:MODELRIG_GEN_MODEL = "<modellen fra ollama list>"
$env:MODELRIG_ADMIN_KEY = [guid]::NewGuid().ToString("N"); $env:MODELRIG_ADMIN_KEY | Set-Content "$T\admin.txt"
$env:MODELRIG_DATA = "$T\devices.json"; $env:MODELRIG_DB = "$T\rag.db"
$env:KALIV_AGENT3_MEMORY_DB = "$T\memory.db"; $env:KALIV_AGENT3_MEMORY_STORE = "legacy"
"KALIV_MEMORY4_CHAT_ENABLED","KALIV_MEMORY4_CHAT_WRITE_ENABLED","KALIV_MEMORY4_CONTEXT_ENABLED","KALIV_MEMORY4_WRITE_ENABLED","KALIV_PERSONAL_MEMORY_API","KALIV_PERSONAL_MEMORY_GRANT_ADMIN","KALIV_CONVERSATIONS_API" | ForEach-Object { Set-Item "env:$_" 1 }
powershell -ExecutionPolicy Bypass -File deploy\run-windows.ps1
```

`legacy` er det ukrypterede lager. Det er nok til opdigtede oplysninger og må ikke bruges til rigtige.

**0.4 Par telefon og pc,** og giv dem adgang (vindue B). Pc-appens lokale URL er `http://127.0.0.1:8080`, stien
`/api/v1/chat`. Par også en tredje enhed, hvis du har en; den skal *ikke* have adgang.

```powershell
$T = "C:\Rig\hukommelse-test"; $B = "http://127.0.0.1:8080"; $H = @{ "X-Admin-Key" = (Get-Content "$T\admin.txt") }
(Invoke-RestMethod "$B/api/v1/pair/start" -Method Post -Headers $H -ContentType "application/json" -Body "{}").code
```

Kør blokken én gang for hver enhed. Derefter:

```powershell
(Get-Content "$T\devices.json" -Raw | ConvertFrom-Json).devices | Format-Table id, name
```

```powershell
foreach ($id in "<telefonens id>", "<pc'ens id>") { Invoke-RestMethod "$B/api/v1/admin/devices/$id/grants/personal-memory" -Method Put -Headers $H }
```

**0.5 I appene:** riggen er valgt (ikke skyen), og **værktøjer og dokumenter er slået fra**. Kun almindelige
beskeder til riggen læser og skriver hukommelse. Tale gør det heller ikke.

## 1. Rejsen

Brug en **ny samtale** til hvert spørgsmål; ellers kan svaret komme fra samtalen.

| # | Hvor | Gør | Bestået, når |
|---|---|---|---|
| 1 | Telefon | Skriv: Husk, at mit testprojekt hedder Solsikke | Svaret slutter normalt. Notér, om det ser ud til at hænge |
| 2 | Pc | Åbn Hukommelse | Mindet står der inden for et minut. Notér sekunder |
| 3 | Pc | Ny samtale: Hvad hedder mit testprojekt? | Svaret siger Solsikke |
| 4 | Tredje enhed | Samme spørgsmål; åbn Hukommelse | Svaret kender det ikke; Hukommelse siger, at enheden ikke har adgang |
| 5 | Rig | Ctrl+C i vindue A, og kør sidste linje i 0.3 igen | Begge starter |
| 6 | Telefon | Ny samtale: samme spørgsmål | Solsikke |
| 7 | Pc | Ret mindet til: Husk, at mit testprojekt hedder Kornblomst | Kun den nye tekst står der |
| 8 | Telefon | Ny samtale: samme spørgsmål | Kornblomst, ikke Solsikke |
| 9 | Telefon | Åbn Hukommelse, vælg Glem, og bekræft | "✓ Glemt." |
| 10 | Pc | Hent listen igen; ny samtale: samme spørgsmål | Mindet er væk; svaret kender det ikke |
| 11 | Rig | Genstart som i 5; spørg igen på begge | Det kommer ikke tilbage |

**2. Når noget går i stykker** (skriv et nyt opdigtet minde først)

| # | Gør | Bestået, når |
|---|---|---|
| 1 | Telefon: skriv en ny ting, og luk appen, så snart svaret er færdigt | Mindet kommer alligevel |
| 2 | Telefon i flytilstand, tryk Glem | "Riggen kan ikke nås. Intet er ændret." Mindet er der stadig bagefter |
| 3 | Telefon: Glem, og tryk straks Tilbage; åbn Hukommelse igen | Der står, hvad der skete, og listen passer |
| 4 | Telefon: vend skærmen under en rettelse | Appen går ikke ned, og listen passer |
| 5 | Vindue B: `Invoke-RestMethod "$B/api/v1/admin/devices/<telefonens id>/grants/personal-memory" -Method Delete -Headers $H` med Hukommelse åben; tryk Hent igen på telefonen | Listen ryddes, og appen siger hvorfor |
| 6 | Telefon: skærmbillede af Hukommelse, og se på listen over åbne apps | Intet minde kan ses |
| 7 | Slå TalkBack til (telefon) og Oplæser (pc): Ret og Glem | Knapper og beskeder læses op |

**3. Ryd op:** Ctrl+C i vindue A, luk begge vinduer (kontakterne findes kun der), slet `C:\Rig\hukommelse-test`,
start appliancen, og par telefonen med den igen, hvis den beder om det.

## Hvad prøven ikke afgør

Det krypterede lager og dets indeks, rigtige oplysninger, backup og opbevaring (O4), Ollamas egress-lås og de
øvrige stop under "Activation stops". **En grøn prøve tænder ikke for noget.** Send SHA, model, tabellerne og det,
der undrede dig; skriv aldrig rigtige oplysninger ind.
