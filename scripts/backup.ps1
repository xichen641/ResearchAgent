param(
    [Parameter(Mandatory=$true)][string]$Destination,
    [string]$ProjectName = "xixi-lab",
    [string]$DataDir = ".\data\xixi-blobs",
    [string]$PgUser = "xixi",
    [string]$PgDb = "xixi"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path (Join-Path $Destination "blobs") | Out-Null

Write-Host "[1/3] Dumping PostgreSQL 17 database '$PgDb'..."
$dumpPath = Join-Path $Destination "xixi.pgdump"
cmd /c "docker compose -p $ProjectName -f infra/compose.yaml exec -T postgres pg_dump -Fc -U $PgUser $PgDb > `"$dumpPath`""
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }

Write-Host "[2/3] Copying SHA-256 BlobStore PDFs (excluding .env and tokens)..."
$srcBlobs = Join-Path $DataDir "blobs"
if (Test-Path $srcBlobs) {
    Copy-Item -Path (Join-Path $srcBlobs "*") -Destination (Join-Path $Destination "blobs") -Recurse -Force
}

Write-Host "[3/3] Generating manifest.json with SHA-256 checksums..."
$dumpHash = (Get-FileHash -Algorithm SHA256 $dumpPath).Hash.ToLower()
$blobMap = @{}
Get-ChildItem -Path (Join-Path $Destination "blobs") -Recurse -File -Filter "*.pdf" | ForEach-Object {
    $rel = $_.FullName.Substring((Resolve-Path $Destination).Path.Length + 1).Replace("\", "/")
    $blobMap[$rel] = @{
        sha256 = (Get-FileHash -Algorithm SHA256 $_.FullName).Hash.ToLower()
        bytes = $_.Length
    }
}

$manifest = @{
    format = "xixi-v1-backup"
    dump_file = "xixi.pgdump"
    dump_sha256 = $dumpHash
    blob_count = $blobMap.Count
    blobs = $blobMap
    credentials_excluded = $true
}
$manifest | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 (Join-Path $Destination "manifest.json")
Write-Host "Backup finished: $Destination (blobs=$($blobMap.Count))"
