# Warehouse backend (API + MCP at /mcp) on this PC for Dify on boldernas.
# MCP access: no shared key, only from boldernas (MCP_ALLOWED_CLIENTS); the Windows
# firewall rule limits port 8000 to boldernas as well. Keys for the API roles are
# random, created once in .env.backend (gitignored, never committed).
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$envFile = Join-Path $PSScriptRoot '.env.backend'
if (-not (Test-Path $envFile)) {
    $rand = { -join ((1..32) | ForEach-Object { '{0:x2}' -f (Get-Random -Maximum 256) }) }
    @("WAREHOUSE_SERVICE_KEY=$(& $rand)", "WAREHOUSE_APPROVER_KEY=$(& $rand)") | Set-Content $envFile -Encoding ascii
}
Get-Content $envFile | ForEach-Object { $k, $v = $_ -split '=', 2; Set-Item "env:$k" $v }
$env:APP_ENV = 'production'
$env:MCP_API_KEY = 'none'
$env:MCP_ALLOWED_CLIENTS = '192.168.1.97/32,127.0.0.1/32'
$env:AUDIT_LOG_PATH = 'logs/audit.jsonl'
& .\.venv\Scripts\python.exe -m uvicorn backend:app --host 0.0.0.0 --port 8000