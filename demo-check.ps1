# Pre-demo check for the Dify variant: resets the warehouse to its start state, warms the models
# and checks every dependency. Run on the PC that hosts Ollama and the backend, a few minutes before the demo.
#   .\demo-check.ps1            reset + warm-up + checks
#   .\demo-check.ps1 -NoReset   keep the current warehouse state
param([switch]$NoReset)
$ErrorActionPreference = 'Stop'
$task = 'Magazijn-backend voor Dify'
$ollama = 'http://127.0.0.1:11434'
$ok = $true
function Report($name, $good, $detail) { $mark = if ($good) { 'OK  ' } else { 'FOUT' }; Write-Host "$mark $name $detail"; if (-not $good) { $script:ok = $false } }

if (-not $NoReset) {
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    $c = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    if ($c) { Stop-Process -Id $c.OwningProcess -Force }
    # Wait until the old instance is really gone, otherwise Start-ScheduledTask is ignored (task still "Running").
    for ($i = 0; $i -lt 20 -and (Get-ScheduledTask -TaskName $task).State -eq 'Running'; $i++) { Start-Sleep -Milliseconds 500 }
    Start-ScheduledTask -TaskName $task
    for ($i = 0; $i -lt 30; $i++) { try { Invoke-RestMethod "http://127.0.0.1:8000/health" -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep -Seconds 1 } }
}
try { $h = Invoke-RestMethod "http://127.0.0.1:8000/health" -TimeoutSec 5; Report 'Backend (WMS + MCP)' ($h.status -eq 'ok') ($(if ($NoReset) { '' } else { 'teruggezet naar beginstand' })) } catch { Report 'Backend (WMS + MCP)' $false $_.Exception.Message }

try { $tags = (Invoke-RestMethod "$ollama/api/tags" -TimeoutSec 5).models.name } catch { $tags = @(); Report 'Ollama' $false $_.Exception.Message }
foreach ($m in 'nimble:latest', 'qwen3.5:9b', 'qwen3.6:27b') { Report "Model $m" ($tags -contains $m) '' }

# Warm the Jev flow's two models so the first question in the demo is fast (nimble + qwen3.5:9b fit in 16 GB VRAM).
foreach ($m in 'qwen3.5:9b') {
    try {
        $t = Get-Date
        Invoke-RestMethod -Method Post "$ollama/api/generate" -ContentType 'application/json' -TimeoutSec 120 -Body (@{ model = $m; keep_alive = '3h' } | ConvertTo-Json) | Out-Null
        Report "Warm $m" $true ("{0:N1} s" -f ((Get-Date) - $t).TotalSeconds)
    } catch { Report "Warm $m" $false $_.Exception.Message }
}
try {
    $body = '{"model":"nimble","keep_alive":"3h","state":{"vraag":"Wat is de status van order 1042?"},"questions":{"intent":{"type":"choice","instructions":"Wat wil de medewerker?","criteria":{"order":"Een specifieke order","anders":"Iets anders"}}}}'
    $r = Invoke-RestMethod -Method Post "$ollama/v1/systemone" -ContentType 'application/json' -Body $body -TimeoutSec 30
    Report 'Jev-beslismodel (warm, 3 uur)' ($r.answers.intent.choice -eq 'order') ("keuze {0}" -f $r.answers.intent.choice)
} catch { Report 'Jev-beslismodel' $false $_.Exception.Message }
try { $d = Invoke-WebRequest 'https://dify.home:8443/' -UseBasicParsing -TimeoutSec 10; Report 'Dify (dify.home)' ($d.StatusCode -lt 400) '' } catch { Report 'Dify (dify.home)' $false $_.Exception.Message }

if ($ok) { Write-Host "`nKlaar voor de demo." } else { Write-Host "`nNiet alles is groen: zie FOUT hierboven."; exit 1 }


