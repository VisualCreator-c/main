param([string]$Python, [string]$ISCC)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
Push-Location $root
try {
    function Invoke-Checked($program, [string[]]$arguments) {
        & $program @arguments
        if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $program" }
    }
    $version = & $Python -c "import sys;sys.path.insert(0,'src');from jarvisai import __version__;from jarvisai.build_flags import BUILD_CHANNEL;assert BUILD_CHANNEL=='development';print(__version__)"
    if ($LASTEXITCODE -ne 0) { throw 'Development build required' }
    $buildArguments = @('scripts/build_exe.py','--installer')
    if ($ISCC) { $buildArguments += @('--iscc',$ISCC) }
    Invoke-Checked $Python $buildArguments
} finally { Pop-Location }
