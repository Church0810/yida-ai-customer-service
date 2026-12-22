param([ValidateRange(1,65535)][int]$Port = 8010)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeRoot = [System.IO.Path]::GetFullPath((Join-Path $projectRoot 'data\runtime'))
$recordPath = Join-Path $runtimeRoot "local-$Port.json"
if (-not (Test-Path -LiteralPath $recordPath)) { throw 'No owned process record; stop an existing development server in its own terminal.' }
$record = Get-Content -LiteralPath $recordPath -Raw | ConvertFrom-Json
$process = Get-Process -Id $record.pid -ErrorAction SilentlyContinue
if (-not $process) { Remove-Item -LiteralPath $recordPath; Write-Output 'Owned process already stopped.'; exit 0 }
$details = Get-CimInstance Win32_Process -Filter "ProcessId=$($record.pid)"
$expectedEntry = Join-Path $PSScriptRoot 'run-local.py'
$stopFull = [System.IO.Path]::GetFullPath($record.stopFile)
if ($process.StartTime.ToUniversalTime().Ticks.ToString() -ne $record.startedTicks -or $record.entry -ne $expectedEntry -or -not $details.CommandLine.Contains($expectedEntry) -or [System.IO.Path]::GetDirectoryName($stopFull) -ne $runtimeRoot -or [System.IO.Path]::GetExtension($stopFull) -ne '.stop') {
    throw 'Process identity or stop path differs; refused to signal an unrelated process.'
}
Set-Content -LiteralPath $stopFull -Value 'stop' -Encoding ASCII
if (-not $process.WaitForExit(55000)) { throw 'Graceful shutdown still running; ownership record retained. No process was forcibly killed.' }
Remove-Item -LiteralPath $recordPath
Write-Output 'Stopped owned local service gracefully.'
