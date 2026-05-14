param(
    [string]$OutputDir = "release_assets",
    [string]$PdfDir = "pdf",
    [string]$KnowledgeBaseDir = "knowledge_base"
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path ".").Path
$outPath = Join-Path $repoRoot $OutputDir
New-Item -ItemType Directory -Force -Path $outPath | Out-Null

function New-ZipAsset {
    param(
        [string]$SourceDir,
        [string]$ZipName
    )

    if (-not (Test-Path -LiteralPath $SourceDir)) {
        Write-Warning "Skipping missing directory: $SourceDir"
        return $null
    }

    $resolved = (Resolve-Path -LiteralPath $SourceDir).Path
    if (-not $resolved.StartsWith($repoRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to package path outside repository: $resolved"
    }

    $zipPath = Join-Path $outPath $ZipName
    if (Test-Path -LiteralPath $zipPath) {
        Remove-Item -LiteralPath $zipPath -Force
    }

    Compress-Archive -Path (Join-Path $resolved "*") -DestinationPath $zipPath -CompressionLevel Optimal
    return Get-Item -LiteralPath $zipPath
}

$assets = @()
$pdfAsset = New-ZipAsset -SourceDir $PdfDir -ZipName "comsol-docs-pdf.zip"
if ($pdfAsset) { $assets += $pdfAsset }

$kbAsset = New-ZipAsset -SourceDir $KnowledgeBaseDir -ZipName "comsol-rag-knowledge-base.zip"
if ($kbAsset) { $assets += $kbAsset }

$checksumPath = Join-Path $outPath "SHA256SUMS.txt"
$lines = foreach ($asset in $assets) {
    $hash = Get-FileHash -Algorithm SHA256 -LiteralPath $asset.FullName
    "$($hash.Hash.ToLowerInvariant())  $($asset.Name)"
}
$lines | Set-Content -LiteralPath $checksumPath -Encoding ascii

Write-Host "Release assets:"
foreach ($asset in $assets) {
    $sizeGb = [math]::Round($asset.Length / 1GB, 3)
    Write-Host "- $($asset.FullName) ($sizeGb GB)"
}
Write-Host "- $checksumPath"
