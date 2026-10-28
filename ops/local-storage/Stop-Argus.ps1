$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($PSScriptRoot)
$expected = Join-Path $root 'tools\python\python.exe'
$script = Join-Path $root 'app\archive_api.py'
foreach ($port in @(8765,8766)) {
    $listeners = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    foreach ($listener in $listeners) {
        $process = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $listener.OwningProcess)
        if ($process.ExecutablePath -eq $expected -and $process.CommandLine.Contains($script)) {
            Stop-Process -Id $process.ProcessId
        }
    }
}
Write-Output 'Local Argus API stopped. PostgreSQL was left running.'
