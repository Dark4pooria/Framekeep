# Builds the Framekeep folder: Framekeep.exe plus everything it needs.
# Close Framekeep first. Your settings and sign-in live elsewhere and are not touched.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = '.venv\Scripts\python.exe'
$work = Join-Path $env:TEMP 'framekeep-build'

& $python make_icon.py
if ($LASTEXITCODE) { throw 'Drawing the icon failed.' }
& $python -m PyInstaller app.py --noconfirm --clean --onedir --windowed --name Framekeep --icon "$PSScriptRoot\icon.ico" `
    --add-data "$PSScriptRoot\ui;ui" --contents-directory lib --exclude-module tkinter --exclude-module unittest `
    --distpath "$work\dist" --workpath "$work\work" --specpath $work --log-level WARN
if ($LASTEXITCODE) { throw 'PyInstaller failed.' }

if (Test-Path Framekeep) { Remove-Item Framekeep -Recurse -Force }
Move-Item "$work\dist\Framekeep" Framekeep
New-Item -ItemType Directory Framekeep\bin | Out-Null
Copy-Item bin\yt-dlp.exe, bin\ffmpeg.exe, bin\deno.exe Framekeep\bin
Remove-Item $work -Recurse -Force
"Built Framekeep\Framekeep.exe"
