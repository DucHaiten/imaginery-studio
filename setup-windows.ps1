[CmdletBinding()]
param(
    [string]$Destination,
    [string]$ContentZip,
    [string]$Archive,
    [switch]$InPlace,
    [switch]$RemoveContentAfterExtract,
    [switch]$SkipSmoke
)
$ErrorActionPreference = 'Stop'
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Imaginery requires Windows x64.' }
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
    if (-not (Test-Path $vswhere)) { throw 'Install Visual Studio 2022 Build Tools with Desktop development with C++ to build from source. The release ZIP does not need build tools.' }
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $vs) { throw 'Visual Studio x64 C++ build tools were not found.' }
    $vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
    $variables = & $env:ComSpec /s /c "`"`"$vcvars`" >nul && set`""
    if ($LASTEXITCODE -ne 0) { throw 'Visual Studio environment initialization failed.' }
    foreach ($line in $variables) {
        if ($line -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process') }
    }
}
$python = Get-Command python.exe -ErrorAction SilentlyContinue
if (-not $python) { throw 'Python 3.12 x64 is required on the source build host.' }
$arguments = @((Join-Path $PSScriptRoot 'tools\build_windows.py'))
if ($Destination) { $arguments += @('--destination', $Destination) }
if ($ContentZip) { $arguments += @('--content-zip', $ContentZip) }
if ($Archive) { $arguments += @('--archive', $Archive) }
if ($InPlace) { $arguments += '--in-place' }
if ($RemoveContentAfterExtract) { $arguments += '--remove-content-after-extract' }
if ($SkipSmoke) { $arguments += '--skip-smoke' }
& $python.Source @arguments
if ($LASTEXITCODE -ne 0) { throw "Windows build failed with exit code $LASTEXITCODE" }
