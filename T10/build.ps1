. (Join-Path $PSScriptRoot 'tools.ps1')
& $T10IdfPython (Join-Path $env:IDF_PATH 'tools/idf.py') -C (Join-Path $PSScriptRoot 'firmware') -B (Join-Path $PSScriptRoot 'build') build
exit $LASTEXITCODE
