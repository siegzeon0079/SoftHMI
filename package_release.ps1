param(
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Virtual environment Python not found at $Python"
}

if (-not $SkipTests) {
    Write-Host "Running offline unit tests..." -ForegroundColor Cyan
    $env:QT_QPA_PLATFORM = "offscreen"
    & $Python tests\test_offline_suite.py
    if ($LASTEXITCODE -ne 0) { throw "Offline unit tests failed." }

    Write-Host "Running Simulation Mode integration tests..." -ForegroundColor Cyan
    & $Python tests\test_sim_mode.py
    if ($LASTEXITCODE -ne 0) { throw "Simulation Mode tests failed." }
}

$ExePath = Join-Path $RepoRoot "dist\SoftHMI.exe"
if (-not (Test-Path $ExePath)) {
    throw "dist\SoftHMI.exe not found. Run .\build_exe.ps1 first."
}

Write-Host "Running smoke test on dist\SoftHMI.exe..." -ForegroundColor Cyan
$env:QT_QPA_PLATFORM = "offscreen"
$p = Start-Process -FilePath $ExePath -ArgumentList "--smoke-test" -Wait -PassThru
if ($p.ExitCode -ne 0) {
    throw "SoftHMI.exe --smoke-test failed with exit code $($p.ExitCode)."
}

$ReleaseRoot = Join-Path $RepoRoot "release"
$StagingDir = Join-Path $ReleaseRoot "SoftHMI_Release"
if (Test-Path $StagingDir) {
    Remove-Item -Recurse -Force $StagingDir
}
New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null

Copy-Item $ExePath (Join-Path $StagingDir "SoftHMI.exe")
Copy-Item (Join-Path $RepoRoot "README.md") (Join-Path $StagingDir "README.md")
Copy-Item (Join-Path $RepoRoot "TODO.md") (Join-Path $StagingDir "TODO.md")
Copy-Item -Recurse (Join-Path $RepoRoot "sysmac_plc") (Join-Path $StagingDir "sysmac_plc")

$Stamp = Get-Date -Format "yyyyMMdd"
$ZipPath = Join-Path $ReleaseRoot "SoftHMI_Release_$Stamp.zip"
if (Test-Path $ZipPath) {
    Remove-Item -Force $ZipPath
}
Compress-Archive -Path (Join-Path $StagingDir "*") -DestinationPath $ZipPath -Force

$ZipSizeMB = [Math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "Release package created: $ZipPath ($ZipSizeMB MB)" -ForegroundColor Green
