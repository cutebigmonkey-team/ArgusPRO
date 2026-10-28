param([switch]$TestArchive)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$port = if ($TestArchive) { 8766 } else { 8765 }
$config = if ($TestArchive) { 'archive-api-test.json' } else { 'archive-api.json' }
$key = if ($TestArchive) { 'archive-test-access-key.txt' } else { 'archive-access-key.txt' }
$url = "http://127.0.0.1:$port/#/archive"
$python = Join-Path $root 'tools\python\python.exe'
$script = Join-Path $root 'app\archive_api.py'
if (-not (Test-Path -LiteralPath (Join-Path $root ('private\' + $config)))) { throw 'Run setup-api.py first.' }
try { $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/" -TimeoutSec 2 } catch { $response = $null }
if (-not $response) {
    $arguments = '"' + $script + '" --root "' + $root + '" --config ' + $config + ' --port ' + $port
    Start-Process -FilePath $python -ArgumentList $arguments -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $root "logs\api-$port.log") `
        -RedirectStandardError (Join-Path $root "logs\api-$port-error.log") | Out-Null
    $ready = $false
    for ($i=0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 300
        try { Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/" -TimeoutSec 1 | Out-Null; $ready=$true; break } catch {}
    }
    if (-not $ready) { throw 'Argus API did not start. See logs.' }
}
# Explicitly requested by launching this shortcut: key stays out of URLs and logs.
Get-Content -Raw -LiteralPath (Join-Path $root ('private\' + $key)) | ForEach-Object { $_.Trim() } | Set-Clipboard
Start-Process $url
Write-Output 'Argus opened. The local access key is on the clipboard; paste it into the login field.'
