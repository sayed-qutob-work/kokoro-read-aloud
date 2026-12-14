# Kokoro read-aloud: the whole Windows setup in one step. In PowerShell:
#   irm https://raw.githubusercontent.com/sayed-qutob-work/kokoro-read-aloud/main/windows/setup.ps1 | iex
# Running it again updates the code and repairs the install; settings, logs
# and the model files stay. Everything goes to %LOCALAPPDATA%\kokoro-read-aloud,
# except AutoHotkey, which goes to its usual per-user folder.
# Keep this file ASCII: PowerShell 5.1 reads a BOM-less file as ANSI.

& {
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # Invoke-WebRequest is many times slower with its progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072  # TLS 1.2

# KOKORO_ZIP: a local zip of the repo to install instead, for testing before a push
$RepoZip = if ($env:KOKORO_ZIP) { $env:KOKORO_ZIP } else { 'https://github.com/sayed-qutob-work/kokoro-read-aloud/archive/refs/heads/main.zip' }
# The uv that wrote uv.lock, as in linux/kokoro_setup.py; the hash is the one on its release page.
$UvUrl = 'https://github.com/astral-sh/uv/releases/download/0.12.24/uv-x86_64-pc-windows-msvc.zip'
$UvSha256 = '7c38608c8a18ee137d748a1773053b07ec8f3a30fab49aebaa6f4e4efeceb019'
# AutoHotkey's exe is not code-signed upstream; this hash is on its GitHub release and matches autohotkey.com's zip.
$AhkUrl = 'https://github.com/AutoHotkey/AutoHotkey/releases/download/v2.0.34/AutoHotkey_2.0.34.zip'
$AhkSha256 = 'a7e5459aff855adb13a82243921c3d19ac773f2b531ce0bcb0eeacd82e20ee41'
$Root = Join-Path $env:LOCALAPPDATA 'kokoro-read-aloud'
$Ahk = Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2'  # where start_tts.vbs looks first
$UvDir = Join-Path $Root '.uv'
$Python = Join-Path $Root 'env\Scripts\python.exe'
$Server = 'http://127.0.0.1:5111'

function Step($n, $text) { Write-Host "[$n/8] $text" -ForegroundColor Cyan }

function Fetch($url, $out, $sha256) {
    Invoke-WebRequest $url -OutFile $out -UseBasicParsing
    if ($sha256 -and (Get-FileHash $out -Algorithm SHA256).Hash -ne $sha256) {
        Remove-Item $out
        throw "$url did not match its SHA-256, so it was not used."
    }
}

function Run($exe) {
    $ErrorActionPreference = 'Continue'  # uv reports progress on stderr, which PowerShell 5.1 can turn into errors
    & $exe @args
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path $exe -Leaf) $args failed (exit code $LASTEXITCODE)." }
}

function Stop-Kokoro {
    # the server, highlighter and tray (Pythons under $Root) and the hotkeys (AutoHotkey running $Root\read_aloud.ahk)
    Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $PID -and ($_.ExecutablePath -like "$Root\*" -or $_.CommandLine -like "*$Root\*")
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

try {
    Step 1 'Checking Windows'
    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'Kokoro needs 64-bit Windows on an Intel or AMD processor.' }
    # Smart App Control blocks the unsigned compiled parts of the voice's packages (docs/AUDIT.md), with no per-app exception.
    $sac = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' -ErrorAction SilentlyContinue).VerifiedAndReputablePolicyState
    if ($sac -eq 1) {
        throw ("Smart App Control is on, and it blocks parts of the voice. Turn it off in Windows Security > " +
               "App & browser control > Smart App Control settings, restart the PC, then run this again.")
    }
    if ($sac -eq 2) {
        Write-Warning ("Smart App Control is in evaluation mode. If Windows turns it on later, Kokoro stops starting: " +
                       "turn it off then, in Windows Security > App & browser control.")
    }
    $build = if (Get-CimInstance Win32_VideoController | Where-Object Name -match 'NVIDIA') { 'cuda' } else { 'cpu' }
    Write-Host ("  " + $(if ($build -eq 'cuda') { 'NVIDIA graphics found: the GPU build, about 4 GB to download.' }
                         else { 'No NVIDIA graphics: the CPU build, about 0.2 GB to download.' }))
    New-Item -ItemType Directory -Force $UvDir | Out-Null
    Stop-Kokoro  # files in use cannot be replaced

    Step 2 'Visual C++ runtime'
    $vc = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
                           'HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64' -ErrorAction SilentlyContinue
    if ($vc | Where-Object Installed -eq 1) { Write-Host '  already installed' } else {
        Write-Host '  installing it; Windows asks for permission'
        $f = Join-Path $env:TEMP 'vc_redist.x64.exe'
        Fetch 'https://aka.ms/vs/17/release/vc_redist.x64.exe' $f
        $sig = Get-AuthenticodeSignature $f
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
            throw 'The Visual C++ runtime download is not signed by Microsoft, so it was not run.'
        }
        $p = Start-Process $f '/install /passive /norestart' -Wait -PassThru
        if ($p.ExitCode -notin 0, 1638, 3010) { throw "The Visual C++ runtime did not install (exit code $($p.ExitCode))." }
    }

    Step 3 'uv (installs Python and the packages)'
    $uv = Join-Path $UvDir 'uv.exe'
    if (-not (Test-Path $uv) -or "$(& $uv --version)" -notlike 'uv 0.12.24*') {
        $zip = Join-Path $env:TEMP 'uv.zip'
        Fetch $UvUrl $zip $UvSha256
        Expand-Archive $zip $UvDir -Force
    }

    Step 4 'Kokoro read-aloud (latest version from GitHub)'
    $zip = Join-Path $env:TEMP 'kokoro-read-aloud.zip'
    $src = Join-Path $env:TEMP 'kokoro-read-aloud-src'
    if (Test-Path $RepoZip) { Copy-Item $RepoZip $zip } else { Fetch $RepoZip $zip }
    Remove-Item $src -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive $zip $src
    robocopy (Get-ChildItem $src -Directory)[0].FullName $Root /E /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying the code to $Root failed (robocopy $LASTEXITCODE)." }

    Step 5 'Python 3.12 and the voice packages'
    $env:UV_NO_CONFIG = '1'
    $env:UV_CACHE_DIR = Join-Path $UvDir 'cache'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $UvDir 'python'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:UV_PROJECT_ENVIRONMENT = Join-Path $Root 'env'
    Run $uv python install 3.12 --no-bin --no-registry
    Run $uv sync --frozen --extra $build --compile-bytecode --project $Root

    Step 6 'The voice model (checked against its SHA-256)'
    if ($build -eq 'cpu') { Run $Python (Join-Path $Root 'model_files.py') fetch paradee }
    else { Run $Python (Join-Path $Root 'model_files.py') fetch }

    Step 7 'AutoHotkey v2 (the hotkeys)'
    if ((Test-Path "$Ahk\AutoHotkey64.exe") -or (Test-Path "$env:ProgramFiles\AutoHotkey\v2\AutoHotkey64.exe")) {
        Write-Host '  already installed'
    } else {
        $zip = Join-Path $env:TEMP 'autohotkey.zip'
        Fetch $AhkUrl $zip $AhkSha256
        Expand-Archive $zip $Ahk -Force
        New-Item (Join-Path $UvDir 'ahk-installed-by-kokoro') -Force | Out-Null  # so uninstall removes only ours
    }

    Step 8 'Shortcuts, then a test sentence'
    $shell = New-Object -ComObject WScript.Shell
    foreach ($dir in [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Startup')) {
        $link = $shell.CreateShortcut((Join-Path $dir 'Kokoro read-aloud.lnk'))
        $link.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
        $link.Arguments = "`"$Root\start_tts.vbs`""
        $link.WorkingDirectory = $Root
        $link.Save()
    }
    # listed in Settings > Apps, whose Uninstall button runs uninstall.ps1
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\kokoro-read-aloud'
    New-Item $key -Force | Out-Null
    Set-ItemProperty $key DisplayName 'Kokoro read-aloud'
    Set-ItemProperty $key Publisher 'sayed-qutob-work'
    Set-ItemProperty $key InstallLocation $Root
    Set-ItemProperty $key UninstallString "powershell.exe -ExecutionPolicy Bypass -File `"$Root\windows\uninstall.ps1`""
    Set-ItemProperty $key NoModify 1 -Type DWord
    Set-ItemProperty $key NoRepair 1 -Type DWord

    Start-Process (Join-Path $env:WINDIR 'System32\wscript.exe') "`"$Root\start_tts.vbs`""
    $deadline = (Get-Date).AddMinutes(5)
    do {
        Start-Sleep 2
        try { Invoke-RestMethod "$Server/config" | Out-Null; $up = $true } catch { $up = $false }
    } until ($up -or (Get-Date) -gt $deadline)
    if (-not $up) { throw "The voice did not start within 5 minutes. Its log: $Root\server.log" }
    $body = @{ text = 'Kokoro is ready. Select some text anywhere and press Control Alt R.' } | ConvertTo-Json
    Invoke-RestMethod "$Server/speak" -Method Post -ContentType 'application/json' -Body $body | Out-Null

    Write-Host ''
    Write-Host 'Kokoro read-aloud is installed.' -ForegroundColor Green
    Write-Host '  Select text anywhere and press Ctrl+Alt+R. Ctrl+Alt+S stops; Ctrl+Alt+T reads the clipboard.'
    Write-Host '  It starts with Windows. Voice and speed: its icon in the notification area.'
    Write-Host '  To remove it: Settings > Apps > Installed apps > Kokoro read-aloud > Uninstall.'
} catch {
    Write-Host ''
    Write-Host "Setup stopped: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Running the same command again picks up where it stopped.'
}
}
