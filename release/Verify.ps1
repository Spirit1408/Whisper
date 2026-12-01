param([string]$ExpectedManifestHash)
$ErrorActionPreference = 'Stop'
$manifest = Join-Path $PSScriptRoot 'SHA256SUMS'
$manifestHash = (Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash
if ($ExpectedManifestHash -and $ExpectedManifestHash -ne $manifestHash) { throw 'Manifest checksum mismatch' }
$expected = @{}
foreach ($line in [IO.File]::ReadLines($manifest)) {
    if ($line -cnotmatch '^([a-f0-9]{64})  (.+)$') { throw 'Invalid manifest line' }
    $name = $Matches[2]
    if ($expected.ContainsKey($name)) { throw 'Duplicate manifest entry' }
    $expected[$name] = $Matches[1]
}
$checked = 0
foreach ($file in Get-ChildItem -LiteralPath $PSScriptRoot -File -Recurse -Force) {
    if ($file.FullName -eq $manifest) { continue }
    $name = $file.FullName.Substring($PSScriptRoot.Length + 1).Replace('\', '/')
    if (!$expected.ContainsKey($name)) { throw "Unexpected file: $name" }
    if ((Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne $expected[$name]) {
        throw "Checksum mismatch: $name"
    }
    $expected.Remove($name)
    $checked++
}
if ($expected.Count) { throw "Missing files: $($expected.Count)" }
Write-Output "Verified $checked files. SHA256SUMS $manifestHash"
