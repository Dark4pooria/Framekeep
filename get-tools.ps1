# Downloads yt-dlp, FFmpeg and Deno into bin, from their official pages.
# Each download must match the checksum its makers publish.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue' # the progress bar makes downloads many times slower
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
Set-Location $PSScriptRoot
$work = Join-Path $env:TEMP 'framekeep-tools'

function Get-Checked($url, $sums, $pattern) {
    $file = Join-Path $work ($url -split '/')[-1]
    Invoke-WebRequest $url -OutFile $file -UseBasicParsing
    Invoke-WebRequest $sums -OutFile "$file.sums" -UseBasicParsing
    $expected = [regex]::Match((Get-Content "$file.sums" -Raw), $pattern).Groups[1].Value
    if (-not $expected) { throw "No checksum was found for $url" }
    if ((Get-FileHash $file -Algorithm SHA256).Hash -ne $expected) { throw "$url doesn't match its checksum, so it wasn't used." }
    $file
}

if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory $work, bin -Force | Out-Null

$ytdlp = 'https://github.com/yt-dlp/yt-dlp/releases/latest/download'
Copy-Item (Get-Checked "$ytdlp/yt-dlp.exe" "$ytdlp/SHA2-256SUMS" '(?im)^([0-9a-f]{64})\s+yt-dlp\.exe\s*$') bin -Force

$deno = 'https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip'
Expand-Archive (Get-Checked $deno "$deno.sha256sum" '(?i)\b([0-9a-f]{64})\b') "$work\deno"
Copy-Item "$work\deno\deno.exe" bin -Force

$ffmpeg = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
Expand-Archive (Get-Checked $ffmpeg "$ffmpeg.sha256" '(?i)\b([0-9a-f]{64})\b') "$work\ffmpeg"
Copy-Item "$work\ffmpeg\*\bin\ffmpeg.exe" bin -Force

Remove-Item $work -Recurse -Force
Get-ChildItem bin\yt-dlp.exe, bin\deno.exe, bin\ffmpeg.exe | ForEach-Object { '{0} ({1:N0} MB)' -f $_.Name, ($_.Length / 1MB) }
