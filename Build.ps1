$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$output = Join-Path $root 'build\NovogodniyKanun.exe'
$go = Get-Command go -CommandType Application -ErrorAction SilentlyContinue
if (-not $go) {
    throw 'Go 1.24 or newer is required to rebuild Novogodniy Kanun. The prebuilt EXE runs without Go.'
}
$oldOS = $env:GOOS
$oldArch = $env:GOARCH
$oldCGO = $env:CGO_ENABLED
Push-Location $root
try {
    $env:GOOS = 'windows'
    $env:GOARCH = 'amd64'
    $env:CGO_ENABLED = '0'
    New-Item -ItemType Directory -Path (Split-Path $output) -Force | Out-Null
    & $go.Source build -buildvcs=false -trimpath -ldflags '-H windowsgui -s -w' -o $output .
    if ($LASTEXITCODE -ne 0) { throw "Go build failed (exit code $LASTEXITCODE)." }
    Write-Host "Built: $output"
} finally {
    Pop-Location
    $env:GOOS = $oldOS
    $env:GOARCH = $oldArch
    $env:CGO_ENABLED = $oldCGO
}
