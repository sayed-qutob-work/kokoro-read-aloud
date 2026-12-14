# Removes what windows\setup.ps1 installed: the Kokoro read-aloud folder
# (with its settings, logs and model files), its shortcuts, its entry in
# Settings > Apps, and AutoHotkey if setup installed it. The Visual C++
# runtime stays: other programs use it. Keep this file ASCII (see setup.ps1).

$Root = Join-Path $env:LOCALAPPDATA 'kokoro-read-aloud'
$Ahk = Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2'

Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and ($_.ExecutablePath -like "$Root\*" -or $_.CommandLine -like "*$Root\*")
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep 1  # let Windows release the files of the processes just ended

foreach ($dir in [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Startup')) {
    Remove-Item (Join-Path $dir 'Kokoro read-aloud.lnk') -ErrorAction SilentlyContinue
}
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\kokoro-read-aloud' -ErrorAction SilentlyContinue
if (Test-Path (Join-Path $Root '.uv\ahk-installed-by-kokoro')) {
    Remove-Item $Ahk -Recurse -Force
    if (-not (Get-ChildItem (Split-Path $Ahk))) { Remove-Item (Split-Path $Ahk) }  # the AutoHotkey folder, if now empty
}
Set-Location $env:TEMP  # out of the folder before deleting it
Remove-Item $Root -Recurse -Force -ErrorAction SilentlyContinue
if (Test-Path $Root) {
    Write-Host "Some files are still in use. Restart the PC, then delete $Root" -ForegroundColor Yellow
} else {
    Write-Host 'Kokoro read-aloud is removed.' -ForegroundColor Green
}
Read-Host 'Press Enter to close'
