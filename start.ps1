# Runs cronica in this Windows session and gives drome's host a way to it, until Ctrl+C.
# The way is an SSH tunnel between the two loopbacks: nothing else on the network reaches cronica.
param([string]$DromeHost = "homelab", [int]$Port = 8791, [string]$Folder,
      [ValidateSet("screen", "camera", "microphone", "system")][string[]]$Simulate)
$cronica = Join-Path $PSScriptRoot ".venv\Scripts\cronica.exe"
$arguments = @("serve", "--http", "127.0.0.1:$Port")
if ($Folder) { $arguments += @("--folder", "`"$Folder`"") }
if ($Simulate) { $arguments += @("--simulate") + $Simulate }
$server = Start-Process $cronica $arguments -NoNewWindow -PassThru
try {
    while (-not $server.HasExited) {
        ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -R "127.0.0.1:${Port}:127.0.0.1:${Port}" $DromeHost
        if (-not $server.HasExited) { Write-Host "The tunnel to $DromeHost ended; trying again in 5 seconds."; Start-Sleep 5 }
    }
} finally {
    # Ctrl+C reached the server too: it is given time to save a recording under way.
    if (-not $server.HasExited -and -not $server.WaitForExit(60000)) { taskkill /PID $server.Id /T /F | Out-Null }
}
