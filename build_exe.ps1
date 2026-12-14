param(
    [switch]$Lite
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Virtual environment .venv not found. Run: python -m venv .venv; .venv\Scripts\pip.exe install -r requirements.txt"
}

if (-not (Test-Path ".venv\Scripts\pyinstaller.exe")) {
    Write-Host "Installing PyInstaller into .venv..."
    & .venv\Scripts\pip.exe install pyinstaller
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if ($Lite) {
    $env:SOFTHMI_LITE = "1"
    $exeName = "SoftHMI-Lite.exe"
    $smokeArgs = @("--smoke-test", "--no-designer-check")
    Write-Host "Building standalone SoftHMI-Lite.exe (without Qt Designer)..."
} else {
    $env:SOFTHMI_LITE = "0"
    $exeName = "SoftHMI.exe"
    $smokeArgs = @("--smoke-test")
    Write-Host "Building standalone SoftHMI.exe..."
}

& .venv\Scripts\pyinstaller.exe --noconfirm --clean SoftHMI.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exe = Get-Item "dist\$exeName"
$sizeMb = [math]::Round($exe.Length / 1MB, 2)
Write-Host "Built $($exe.FullName) ($sizeMb MB)"

Write-Host "Running headless smoke test on dist\$exeName..."
$env:QT_QPA_PLATFORM = "offscreen"
$proc = Start-Process -FilePath ".\dist\$exeName" -ArgumentList $smokeArgs -Wait -PassThru
if ($proc.ExitCode -ne 0) {
    Write-Error "Smoke test failed with exit code $($proc.ExitCode)"
}
Write-Host "Smoke test PASSED (ExitCode: $($proc.ExitCode))."
