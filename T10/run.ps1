param(
    [string]$Port='COM18',
    [int]$Duration=86400,
    [string]$Marks='3600,28800,82800',
    [string]$ServerUrl='http://127.0.0.1:8765',
    [string]$Database,
    [string]$Python='python'
)
if(-not $Database){$Database=Join-Path $PSScriptRoot '../.cache/deploy_split/server/server_size/runtime/ecg-live.sqlite3'}
& $Python (Join-Path $PSScriptRoot 'runner.py') --port $Port --duration $Duration --marks $Marks --server-url $ServerUrl --database $Database
exit $LASTEXITCODE
