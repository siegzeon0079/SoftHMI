$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Virtual environment .venv not found. Run: python -m venv .venv; .venv\Scripts\pip.exe install -r requirements.txt"
}

if (-not (Test-Path ".venv\Scripts\pyinstaller.exe")) {
    Write-Host "Installing PyInstaller into .venv..."
    & .venv\Scripts\pip.exe install pyinstaller
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "Building standalone SoftHMI.exe..."
& .venv\Scripts\pyinstaller.exe --noconfirm --clean SoftHMI.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exe = Get-Item "dist\SoftHMI.exe"
$sizeMb = [math]::Round($exe.Length / 1MB, 2)
Write-Host "Built $($exe.FullName) ($sizeMb MB)"

Write-Host "Running headless smoke test on dist\SoftHMI.exe..."
$env:QT_QPA_PLATFORM = "offscreen"
$proc = Start-Process -FilePath ".\dist\SoftHMI.exe" -ArgumentList "--smoke-test" -Wait -PassThru
if ($proc.ExitCode -ne 0) {
    Write-Error "Smoke test failed with exit code $($proc.ExitCode)"
}
Write-Host "Smoke test PASSED (ExitCode: $($proc.ExitCode))."
