param([switch]$Export)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $projectRoot
try {
    $imageVersion = (Get-Content VERSION -Raw).Trim()
    docker build --platform linux/amd64 --target test -t synology-docker-mini-proxy:test .
    if ($LASTEXITCODE -ne 0) { throw 'Container tests failed' }
    docker build --platform linux/amd64 --target runtime --build-arg "VERSION=$imageVersion" -t "synology-docker-mini-proxy:$imageVersion" -t synology-docker-mini-proxy:local .
    if ($LASTEXITCODE -ne 0) { throw 'Image build failed' }
    if ($Export) {
        New-Item -ItemType Directory -Force outputs | Out-Null
        $archive = Join-Path $projectRoot "outputs/synology-docker-mini-proxy-$imageVersion-linux-amd64.tar"
        docker image save --output $archive "synology-docker-mini-proxy:$imageVersion"
        if ($LASTEXITCODE -ne 0) { throw 'Image export failed' }
        $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash.ToLowerInvariant()
        "$hash  $([IO.Path]::GetFileName($archive))" | Set-Content -Encoding ascii "$archive.sha256"
    }
} finally {
    Pop-Location
}
