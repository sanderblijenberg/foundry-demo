# Human approver for the backend started by run-backend.ps1.
#   .\approve.ps1 list
#   .\approve.ps1 approve APR-XXXXXXXX --as sander
Set-Location $PSScriptRoot
Get-Content (Join-Path $PSScriptRoot '.env.backend') | ForEach-Object { $k, $v = $_ -split '=', 2; Set-Item "env:$k" $v }
$env:WAREHOUSE_API_URL = 'http://127.0.0.1:8000'
& .\.venv\Scripts\python.exe tools\approve.py @args