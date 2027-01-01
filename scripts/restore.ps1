param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$ProjectName,
    [switch]$ConfirmDataLoss,
    [string]$DataDir = ".\data\xixi-blobs",
    [string]$PgUser = "xixi",
    [string]$PgDb = "xixi"
)

$ErrorActionPreference = "Stop"
if (-not $ConfirmDataLoss) {
    throw "Refusing restore without -ConfirmDataLoss switch."
}

$manifest = Get-Content -Raw -Encoding UTF8 (Join-Path $Source "manifest.json") | ConvertFrom-Json
$dumpPath = Join-Path $Source $manifest.dump_file
$actualDumpHash = (Get-FileHash -Algorithm SHA256 $dumpPath).Hash.ToLower()
if ($actualDumpHash -ne $manifest.dump_sha256) {
    throw "Dump SHA-256 mismatch!"
}

foreach ($prop in $manifest.blobs.PSObject.Properties) {
    $targetFile = Join-Path $Source $prop.Name.Replace("/", "\")
    if (-not (Test-Path $targetFile)) { throw "Missing blob file: $($prop.Name)" }
    $actual = (Get-FileHash -Algorithm SHA256 $targetFile).Hash.ToLower()
    if ($actual -ne $prop.Value.sha256) { throw "Blob hash mismatch: $($prop.Name)" }
}
Write-Host "Verified pgdump and $($manifest.blob_count) blobs."

docker compose -p $ProjectName -f infra/compose.yaml stop api worker-ingest
docker compose -p $ProjectName -f infra/compose.yaml exec -T postgres psql -U $PgUser -d postgres -c "DROP DATABASE IF EXISTS $PgDb; CREATE DATABASE $PgDb;"
cmd /c "docker compose -p $ProjectName -f infra/compose.yaml exec -T postgres pg_restore -U $PgUser -d $PgDb --no-owner < `"$dumpPath`""
if ($LASTEXITCODE -ne 0) { throw "pg_restore failed" }

New-Item -ItemType Directory -Force -Path (Join-Path $DataDir "blobs") | Out-Null
Copy-Item -Path (Join-Path $Source "blobs\*") -Destination (Join-Path $DataDir "blobs") -Recurse -Force
docker compose -p $ProjectName -f infra/compose.yaml up -d api worker-ingest
Write-Host "Restore verified and services restarted."
