$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root 'runtime\cpython\python.exe'
if (-not (Test-Path $python)) {
    throw 'Windows runtime is missing. Download the Windows x64 release ZIP, or run setup-windows.ps1.'
}
Remove-Item Env:PYTHONHOME, Env:PYTHONPATH -ErrorAction SilentlyContinue
$env:IMAGINERY_ROOT = $root
if (-not $env:IMAGINERY_DEFAULT_PROJECT) { $env:IMAGINERY_DEFAULT_PROJECT = Join-Path $root 'projects\00_welcome' }
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Push-Location $root
try { & $python -I -X utf8 (Join-Path $root 'launch.py') @args; $status = $LASTEXITCODE }
finally { Pop-Location }
exit $status
