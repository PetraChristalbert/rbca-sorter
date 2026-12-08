$ErrorActionPreference = 'Stop'

Set-Location (Join-Path $PSScriptRoot '..')

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

pyinstaller --noconfirm --clean packaging/rb_organizer.spec

$exePath = Join-Path (Get-Location) 'dist\RB C-File Organizer.exe'
if (Test-Path -LiteralPath $exePath) {
    Write-Host "Built Windows executable: $exePath"
} else {
    throw "Expected executable not found at $exePath"
}
