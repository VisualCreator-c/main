# RC9 patch installer for an existing RC8 JarvisAI project.
param([string]$ProjectDir = 'C:\JarvisAI')
$ErrorActionPreference = 'Stop'
$patchDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = [System.IO.Path]::GetFullPath($ProjectDir)

$items = @(
    @{ Rel = "src\jarvisai\ui\pages\workflow_editor.py"; Before = "D28A0D6488307202516DCC0A6BDA650E6CFDD2129440B7151C37F2E9645389C3"; After = "FF448A5B80703D7F0822745CE3291D5DB42353A15143347CCEC7A2E068ADE3BE" }
    @{ Rel = "src\jarvisai\ui\pages\macros_page.py"; Before = "F6F254C8A0254046BB02BA7A269467DD1ADCFCD78C369BCC05D320DC79E78C03"; After = "24F1A01407A46D0C1386121DB28B7607F2DB5E4B07F3D2249D1B99FAD22EFAF0" }
    @{ Rel = "src\jarvisai\workflows\limits.py"; Before = "CC371B79837CBBB23B318B31E750F66CE6EFD4EC471BCDB7D20348997298D693"; After = "A9AF83F843FE7E22F3D9C8F768E5C399A69E3F5EDFD874340EAA2887196A8906" }
 )

# Validate the complete patch BEFORE copying anything.
foreach ($item in $items) {
    $target = Join-Path $ProjectDir $item.Rel
    $source = Join-Path $patchDir $item.Rel
    if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing patch file: $source" }
    if (!(Test-Path -LiteralPath $target -PathType Leaf)) { throw "Missing project file: $target" }
    $sourceHash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    if ($sourceHash -ne $item.After) { throw "Patch checksum mismatch: $source" }
    $current = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
    if ($current -ne $item.Before -and $current -ne $item.After) {
        throw "Local changes found: $target. Nothing was overwritten. Apply a manual merge."
    }
}

$extras = @(
    "tests\test_stage66d_rc9_editor_paste_indent.py",
    "docs\STAGE_6_6D_RC9_EDITOR_PASTE_INDENT.md"
)
foreach ($rel in $extras) {
    $source = Join-Path $patchDir $rel
    $target = Join-Path $ProjectDir $rel
    if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing patch file: $source" }
    if ((Test-Path -LiteralPath $target -PathType Leaf) -and
        (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash) {
        throw "Local file with different contents already exists: $target. Nothing was overwritten."
    }
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$backup = Join-Path $ProjectDir "backups\editor_rc9_$stamp"
$changed = @()
try {
    foreach ($item in $items) {
        $target = Join-Path $ProjectDir $item.Rel
        $source = Join-Path $patchDir $item.Rel
        if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -eq $item.After) { continue }
        $saved = Join-Path $backup $item.Rel
        New-Item -ItemType Directory -Path (Split-Path $saved -Parent) -Force | Out-Null
        Copy-Item -LiteralPath $target -Destination $saved -Force
        $changed += @{ Target = $target; Backup = $saved }
        Copy-Item -LiteralPath $source -Destination $target -Force
    }
    foreach ($rel in $extras) {
        $source = Join-Path $patchDir $rel
        $target = Join-Path $ProjectDir $rel
        if (!(Test-Path -LiteralPath $target)) {
            New-Item -ItemType Directory -Path (Split-Path $target -Parent) -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $target
        }
    }
    $python = Join-Path $ProjectDir '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $python -PathType Leaf) {
        $env:PYTHONPATH = (Join-Path $ProjectDir 'src')
        Push-Location $ProjectDir
        try {
            & $python -m py_compile (Join-Path $ProjectDir 'src\jarvisai\ui\pages\workflow_editor.py') (Join-Path $ProjectDir 'src\jarvisai\ui\pages\macros_page.py') (Join-Path $ProjectDir 'src\jarvisai\workflows\limits.py')
            if ($LASTEXITCODE -ne 0) { throw "Python syntax check failed" }
            & $python -m unittest tests.test_stage66d_rc9_editor_paste_indent -v
            if ($LASTEXITCODE -ne 0) { throw "RC9 tests failed" }
        } finally { Pop-Location }
    }
    Write-Host "RC9 editor patch installed successfully to $ProjectDir" -ForegroundColor Green
    if ($changed.Count -gt 0) { Write-Host "Backups: $backup" }
} catch {
    foreach ($item in $changed) {
        if (Test-Path -LiteralPath $item.Backup) {
            Copy-Item -LiteralPath $item.Backup -Destination $item.Target -Force
        }
    }
    throw
}
