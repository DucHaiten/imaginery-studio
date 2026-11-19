[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Studio,
    [switch]$Rollback,
    [switch]$CheckOnly,
    [string]$Report
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Studio).Path
$python = Join-Path $root 'runtime\cpython\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Existing Windows Studio runtime was not found.' }
Remove-Item Env:PYTHONHOME, Env:PYTHONPATH -ErrorAction SilentlyContinue
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$arguments = @('-I', '-X', 'utf8', (Join-Path $PSScriptRoot 'install_application_update.py'), $root, '--package', $PSScriptRoot)
if ($Rollback) { $arguments += '--rollback' }
if ($CheckOnly) { $arguments += '--check-only' }
if ($Report) { $arguments += @('--report', $Report) }
& $python @arguments
exit $LASTEXITCODE
