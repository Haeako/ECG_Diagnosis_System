param([switch]$Check,[switch]$Mock)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
if(-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
    $root=(Resolve-Path (Join-Path $PSScriptRoot '../../../..')).Path
    $nodePathFile=Join-Path $root '.cache/node/path.txt'
    if(Test-Path -LiteralPath $nodePathFile){$env:PATH=(Get-Content -LiteralPath $nodePathFile -Raw).Trim()+';'+$env:PATH}
}
if(-not $Check) {
    try {
        $state=Invoke-RestMethod 'http://127.0.0.1:8765/api/v1/state' -TimeoutSec 1
        $status=Invoke-RestMethod 'http://127.0.0.1:8765/api/v1/inference/status' -TimeoutSec 1
        $html=Invoke-WebRequest 'http://127.0.0.1:4173' -UseBasicParsing -TimeoutSec 1
        if($state.type -eq 'state' -and $null -ne $status.ready -and $html.Content -match 'ECG Live Monitor') {
            Write-Host 'App already running: http://127.0.0.1:4173';exit 0
        }
    } catch {}
}
$python=Join-Path $PSScriptRoot '.venv/Scripts/python.exe' 
if(-not (Test-Path -LiteralPath $python)){throw 'Missing .venv; install requirements.txt first'}
if(-not $env:ECG_INFERENCE_CONFIG){$env:ECG_INFERENCE_CONFIG=Join-Path $PSScriptRoot 'inference.local.json'}
& $python -c 'import bleak,fastapi,uvicorn,numpy,scipy,torch,sklearn,joblib,pandas,h5py,matplotlib,tqdm'
if($LASTEXITCODE -ne 0){throw 'Missing Python dependencies'}
if(-not (Test-Path 'web/node_modules/vite/bin/vite.js')){throw 'Run npm --prefix web ci first'}
if($Check){Write-Host 'Dependencies OK';exit 0}
& npm.cmd --prefix web run build
if($LASTEXITCODE -ne 0){throw 'Frontend build failed'}
foreach($port in 8765,4173){
    $client=New-Object System.Net.Sockets.TcpClient
    try{$client.Connect('127.0.0.1',$port);throw "Port $port is already in use; stop the existing app first"}
    catch [System.Net.Sockets.SocketException] {} finally {$client.Dispose()}
}
New-Item -ItemType Directory -Force -Path runtime | Out-Null
@{launcher_pid=$PID;started=(Get-Date).ToUniversalTime().ToString('o')} | ConvertTo-Json | Set-Content runtime/app_process.json
$node=(Get-Command node.exe).Source
$vite=Join-Path $PSScriptRoot 'web/node_modules/vite/bin/vite.js'
$web=Start-Process -FilePath $node -ArgumentList @(('"'+$vite+'"'),'preview','--host','127.0.0.1','--port','4173','--strictPort') -WorkingDirectory (Join-Path $PSScriptRoot 'web') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $PSScriptRoot 'runtime/web.log') -RedirectStandardError (Join-Path $PSScriptRoot 'runtime/web.err.log')
if($Mock){$env:ECG_APP_MOCK='1'}else{$env:ECG_APP_MOCK='0'}
Write-Host 'Frontend: http://127.0.0.1:4173'
Write-Host 'API: http://127.0.0.1:8765/docs'
Write-Host 'Ctrl+C stops this server and its frontend process.'
try { & $python -m src.app } finally {if(-not $web.HasExited){Stop-Process -Id $web.Id -ErrorAction SilentlyContinue}}
