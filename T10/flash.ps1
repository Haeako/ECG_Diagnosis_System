param([string]$Port='COM18')
. (Join-Path $PSScriptRoot 'tools.ps1')
& $T10IdfPython -m esptool --chip esp32 --port $Port --baud 460800 --before no-reset --after no-reset write-flash --flash-mode dio --flash-size 4MB --flash-freq 40m 0x1000 (Join-Path $PSScriptRoot 'build/bootloader/bootloader.bin') 0x8000 (Join-Path $PSScriptRoot 'build/partition_table/partition-table.bin') 0x10000 (Join-Path $PSScriptRoot 'build/T10_full_pipeline.bin')
exit $LASTEXITCODE
