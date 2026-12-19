# Builds FramekeepSetup.exe from the Framekeep folder that ..\build.ps1 makes.
# Uses only the compiler that comes with Windows (.NET Framework 4.8).
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$root = Split-Path $here
$app = Join-Path $root 'Framekeep'
$net = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319"
$work = Join-Path $env:TEMP 'framekeep-setup-build'
if (-not (Test-Path "$app\Framekeep.exe")) { throw 'Build the app first, with build.ps1 in the folder above.' }
$version = [regex]::Match((Get-Content "$root\engine\__init__.py" -Raw), 'VERSION = "([\d.]+)"').Groups[1].Value

if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory "$work\app" | Out-Null
Copy-Item "$app\*" "$work\app" -Recurse
Copy-Item "$here\licences.txt" "$work\app"

function Build-Program($out, $title, $extra) {
    $details = Join-Path $work 'Details.cs'
    @"
using System.Reflection;
using System.Runtime.Versioning;
[assembly: AssemblyTitle("$title")]
[assembly: AssemblyProduct("Framekeep")]
[assembly: AssemblyVersion("$version.0")]
[assembly: AssemblyFileVersion("$version.0")]
[assembly: TargetFramework(".NETFramework,Version=v4.8")]
"@ | Set-Content $details -Encoding utf8
    $references = 'WPF\PresentationCore', 'WPF\PresentationFramework', 'WPF\WindowsBase', 'System.Xaml', 'System.IO.Compression' |
        ForEach-Object { "/reference:$net\$_.dll" }
    & "$net\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /warnaserror+ "/out:$out" "/win32icon:$root\icon.ico" `
        "/win32manifest:$here\app.manifest" "/resource:$here\SetupWindow.xaml,window.xaml" @extra @references `
        "$here\Program.cs" "$here\Files.cs" "$here\SetupWindow.cs" "$here\Reel.cs" $details
    if ($LASTEXITCODE) { throw "Compiling '$title' failed." }
}

Build-Program "$work\app\Uninstall.exe" 'Remove Framekeep' @()
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory("$work\app", "$work\payload.zip", 'Optimal', $false)
Build-Program "$root\FramekeepSetup.exe" 'Framekeep Setup' @("/resource:$work\payload.zip,payload.zip")
Remove-Item $work -Recurse -Force
"Built FramekeepSetup.exe ($([math]::Round((Get-Item "$root\FramekeepSetup.exe").Length / 1MB)) MB, version $version)"
