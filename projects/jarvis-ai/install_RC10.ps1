# RC10 hard editor quota patch. Requires RC9 baseline or already-installed RC10.
param([string]$ProjectDir = 'C:\JarvisAI')
$ErrorActionPreference = 'Stop'
$patchDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = [System.IO.Path]::GetFullPath($ProjectDir)

$items = @(
  @{ Rel = 'src\jarvisai\ui\pages\workflow_editor.py'; Before = 'FF448A5B80703D7F0822745CE3291D5DB42353A15143347CCEC7A2E068ADE3BE'; After = '9EAEB9E2E18AE51818ED921112597B4A5C75C28EB073CC2A937D2A4F720AE74B' },
  @{ Rel = 'src\jarvisai\workflows\limits.py'; Before = 'A9AF83F843FE7E22F3D9C8F768E5C399A69E3F5EDFD874340EAA2887196A8906'; After = '6EB1A268B6B139B4218505FE17DE8BE00B3FF144B45E1C64358CA66AC27404C1' },
  @{ Rel = 'tests\test_stage66d_rc9_editor_paste_indent.py'; Before = '7EF38579790D663017282D24A07ED8F089C739349828417420172AC51163F8AE'; After = 'C7A6283BA6548195EA09540BA777486FDD5A60AEEA575452B8A02144CBE2FD2B' }
)
$extras = @(
  'tests\test_stage66d_rc10_hard_editor_quota.py',
  'docs\STAGE_6_6D_RC10_EDITOR_HARD_LIMIT_REPORT.md'
)

# Validate everything first. No partial overwrite on a different local version.
foreach ($item in $items) {
    $from = Join-Path $patchDir $item.Rel
    $to = Join-Path $ProjectDir $item.Rel
    if (!(Test-Path -LiteralPath $from -PathType Leaf)) { throw "Missing patch file: $from" }
    if (!(Test-Path -LiteralPath $to -PathType Leaf)) { throw "Missing project file: $to" }
    if ((Get-FileHash -LiteralPath $from -Algorithm SHA256).Hash -ne $item.After) {
        throw "Patch checksum mismatch: $from"
    }
    $actual = (Get-FileHash -LiteralPath $to -Algorithm SHA256).Hash
    if ($actual -ne $item.Before -and $actual -ne $item.After) {
        throw "Local modifications found: $to. No files changed. Please merge manually."
    }
}
foreach ($rel in $extras) {
    $from = Join-Path $patchDir $rel
    $to = Join-Path $ProjectDir $rel
    if (!(Test-Path -LiteralPath $from -PathType Leaf)) { throw "Missing patch file: $from" }
    if ((Test-Path -LiteralPath $to -PathType Leaf) -and
        (Get-FileHash -LiteralPath $to -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $from -Algorithm SHA256).Hash) {
        throw "Different local file exists: $to. No files changed."
    }
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$backup = Join-Path $ProjectDir "backups\editor_rc10_$stamp"
$changed = @()
$newFiles = @()
try {
    foreach ($item in $items) {
        $to = Join-Path $ProjectDir $item.Rel
        if ((Get-FileHash -LiteralPath $to -Algorithm SHA256).Hash -eq $item.After) { continue }
        $from = Join-Path $patchDir $item.Rel
        $saved = Join-Path $backup $item.Rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $saved) | Out-Null
        Copy-Item -LiteralPath $to -Destination $saved -Force
        $changed += @{ Target = $to; Backup = $saved }
        Copy-Item -LiteralPath $from -Destination $to -Force
    }
    foreach ($rel in $extras) {
        $from = Join-Path $patchDir $rel
        $to = Join-Path $ProjectDir $rel
        if (!(Test-Path -LiteralPath $to -PathType Leaf)) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
            Copy-Item -LiteralPath $from -Destination $to
            $newFiles += $to
        }
    }
    $python = Join-Path $ProjectDir '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $python -PathType Leaf) {
        $oldPythonPath = $env:PYTHONPATH
        $oldQtPlatform = $env:QT_QPA_PLATFORM
        $env:PYTHONPATH = Join-Path $ProjectDir 'src'
        $env:QT_QPA_PLATFORM = 'offscreen'
        Push-Location $ProjectDir
        try {
            & $python -m py_compile `
                (Join-Path $ProjectDir 'src\jarvisai\ui\pages\workflow_editor.py') `
                (Join-Path $ProjectDir 'src\jarvisai\workflows\limits.py')
            if ($LASTEXITCODE -ne 0) { throw "Python syntax check failed" }
            & $python -m unittest tests.test_stage66d_rc10_hard_editor_quota tests.test_stage66d_rc9_editor_paste_indent -v
            if ($LASTEXITCODE -ne 0) { throw "RC10 focused tests failed" }
        } finally {
            Pop-Location
            $env:PYTHONPATH = $oldPythonPath
            $env:QT_QPA_PLATFORM = $oldQtPlatform
        }
    } else {
        Write-Warning "Python venv not found; source files installed but tests not run."
    }
    Write-Host "RC10 editor quota patch installed in $ProjectDir" -ForegroundColor Green
    if ($changed.Count -gt 0) { Write-Host "Backups: $backup" }
} catch {
    foreach ($item in $changed) {
        if (Test-Path -LiteralPath $item.Backup) {
            Copy-Item -LiteralPath $item.Backup -Destination $item.Target -Force
        }
    }
    foreach ($item in $newFiles) {
        if (Test-Path -LiteralPath $item -PathType Leaf) { Remove-Item -LiteralPath $item -Force }
    }
    throw
}
