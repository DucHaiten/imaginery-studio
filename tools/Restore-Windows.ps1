[CmdletBinding()]
param(
    [string]$ArchiveName = 'Imaginery_Studio_v0.2.0_Windows_x64.zip',
    [string]$Destination = $PSScriptRoot,
    [switch]$DeleteParts
)
$ErrorActionPreference = 'Stop'
# A Windows PowerShell child can inherit PowerShell 7's module path. Resolve
# this process's built-in modules first without changing machine settings.
$env:PSModulePath = (Join-Path $PSHOME 'Modules') + ';' + $env:PSModulePath
$archive = Join-Path $PSScriptRoot $ArchiveName
$appDirectory = Join-Path $Destination 'Imaginery-Studio'
if (Test-Path -LiteralPath $appDirectory) {
    throw "Destination already exists: $appDirectory. Choose a different -Destination to preserve existing projects."
}
$checksumFile = "$archive.sha256"
if (-not (Test-Path $checksumFile)) { throw "Missing checksum: $checksumFile" }
$expected = ((Get-Content -LiteralPath $checksumFile -Raw).Trim() -split '\s+')[0]
$parts = @(Get-ChildItem -LiteralPath $PSScriptRoot -File | Where-Object { $_.Name -match ('^' + [regex]::Escape($ArchiveName) + '\.part[0-9]{3}$') } | Sort-Object Name)
if (-not (Test-Path $archive)) {
    if ($parts.Count -eq 0) { throw 'Download every numbered archive part into the same folder before running this script.' }
    $index = 1
    foreach ($part in $parts) {
        if ([int]$part.Name.Substring($part.Name.Length - 3) -ne $index) { throw "Missing archive part $index" }
        $index++
    }
    $temporary = "$archive.joining"
    $output = [System.IO.File]::Create($temporary)
    try {
        foreach ($part in $parts) {
            $input = [System.IO.File]::OpenRead($part.FullName)
            try { $input.CopyTo($output) }
            finally { $input.Dispose() }
        }
    }
    finally { $output.Dispose() }
    Move-Item -LiteralPath $temporary -Destination $archive
}
$hasher = [System.Security.Cryptography.SHA256]::Create()
$archiveStream = [System.IO.File]::OpenRead($archive)
try { $actual = [System.BitConverter]::ToString($hasher.ComputeHash($archiveStream)).Replace('-', '') }
finally { $archiveStream.Dispose(); $hasher.Dispose() }
if ($actual -ne $expected) { throw 'Archive checksum does not match. Extraction was not started.' }
if ($DeleteParts) { $parts | Remove-Item }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($archive, $Destination)
Write-Host ("Ready: " + (Join-Path $Destination 'Imaginery-Studio\run-studio.cmd'))
