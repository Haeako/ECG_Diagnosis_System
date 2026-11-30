$ErrorActionPreference='Stop'
$path=Join-Path $PSScriptRoot 'runtime/app_process.json'
if(-not (Test-Path -LiteralPath $path)){Write-Host 'No app process record';exit 0}
$record=Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
$processes=@(Get-CimInstance Win32_Process)
$root=$processes | Where-Object { $_.ProcessId -eq $record.launcher_pid }
if(-not $root){Write-Host 'Recorded launcher is no longer running';exit 0}
$expected=Join-Path $PSScriptRoot 'start_server.ps1'
if(-not $root.CommandLine.Contains($expected)){throw 'PID identity differs; refusing to stop unrelated process'}
if($root.CreationDate.ToUniversalTime() -lt ([datetime]$record.started).ToUniversalTime().AddSeconds(-10)){throw 'PID start time differs'}
$owned=@([uint32]$root.ProcessId)
$ordered=@([uint32]$root.ProcessId)
do {
    $new=@($processes | Where-Object { $_.ParentProcessId -in $owned -and $_.ProcessId -notin $owned } | ForEach-Object { [uint32]$_.ProcessId })
    $owned+=$new;$ordered+=$new
} while($new.Count -gt 0)
[array]::Reverse($ordered)
foreach($id in $ordered){Stop-Process -Id $id -ErrorAction SilentlyContinue}
Write-Host 'Stopped app-owned server and frontend processes'
