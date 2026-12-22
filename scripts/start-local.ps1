param(
    [ValidateRange(1,65535)][int]$Port = 8010,
    [string]$Database = '',
    [string]$Attachments = '',
    [switch]$Clean,
    [switch]$AllowCloud
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$entryPath = Join-Path $PSScriptRoot 'run-local.py'
$runtimeRoot = Join-Path $projectRoot 'data\runtime'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Missing project Python environment.' }
if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'frontend\dist\index.html'))) { throw 'Run npm.cmd --prefix frontend run build first.' }
if ($Clean -and (-not $Database -or -not $Attachments)) { throw 'Clean startup requires explicit Database and Attachments.' }
# Test the requested port; never terminate its existing owner.
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
try { $listener.Start() } catch { throw "Port $Port is occupied; stop its owner in its original terminal or use another port." }
finally { $listener.Stop() }
New-Item -ItemType Directory -Path $runtimeRoot -Force | Out-Null
$recordPath = Join-Path $runtimeRoot "local-$Port.json"
if (Test-Path -LiteralPath $recordPath) { throw 'Owned process record already exists; use stop-local.ps1 for this port before restarting.' }
$stopPath = Join-Path $runtimeRoot (([guid]::NewGuid().ToString('N')) + '.stop')
$arguments = @('-X', 'utf8', ('"' + $entryPath + '"'), '--port', "$Port", '--stop-file', ('"' + $stopPath + '"'))
if ($Database) { $arguments += @('--database', ('"' + [System.IO.Path]::GetFullPath($Database) + '"')) }
if ($Attachments) { $arguments += @('--attachments', ('"' + [System.IO.Path]::GetFullPath($Attachments) + '"')) }
if ($Clean) { $arguments += '--clean' }
if ($AllowCloud) { $arguments += '--allow-cloud' }
$process = Start-Process -FilePath $pythonPath -ArgumentList $arguments -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $runtimeRoot "local-$Port.out.log") -RedirectStandardError (Join-Path $runtimeRoot "local-$Port.err.log")
$process.Refresh()
$record = @{pid=$process.Id; startedTicks=$process.StartTime.ToUniversalTime().Ticks.ToString(); entry=$entryPath; stopFile=$stopPath; port=$Port}
$record | ConvertTo-Json | Set-Content -LiteralPath $recordPath -Encoding UTF8
for ($attempt=0; $attempt -lt 60; $attempt++) {
    $process.Refresh()
    if ($process.HasExited) { Remove-Item -LiteralPath $recordPath; throw "Startup failed; inspect private data/runtime/local-$Port.err.log." }
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 1
        if ($health.service -eq 'yida-api') {
            $cloudMode = if ($AllowCloud) { 'cloud generation follows CLOUD_CALLS_ENABLED configuration' } else { 'cloud generation disabled' }
            Write-Output "Started: http://127.0.0.1:$Port/chat (PID $($process.Id)); $cloudMode."
            exit 0
        }
    } catch { }
    Start-Sleep -Milliseconds 200
}
# Keep the ownership record so stop-local can still shut down a slow process.
throw "Startup timed out; use stop-local.ps1 -Port $Port and inspect private runtime logs."
