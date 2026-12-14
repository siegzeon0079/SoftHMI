param(
    [switch]$SkipTests,
    [switch]$Lite,
    [string]$CertThumbprint = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Virtual environment Python not found at $Python"
}

$Ruff = Join-Path $RepoRoot ".venv\Scripts\ruff.exe"
if (-not $SkipTests) {
    if (Test-Path $Ruff) {
        Write-Host "Running ruff lint check..." -ForegroundColor Cyan
        & $Ruff check . --output-format concise
        if ($LASTEXITCODE -ne 0) { throw "Ruff lint check failed." }
    }

    Write-Host "Running full pytest suite..." -ForegroundColor Cyan
    $env:QT_QPA_PLATFORM = "offscreen"
    & $Python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Pytest suite failed." }
}

if ($Lite) {
    $ExeName = "SoftHMI-Lite.exe"
    $SmokeArgs = @("--smoke-test", "--no-designer-check")
    $ZipPrefix = "SoftHMI_Lite_Release"
} else {
    $ExeName = "SoftHMI.exe"
    $SmokeArgs = @("--smoke-test")
    $ZipPrefix = "SoftHMI_Release"
}

$ExePath = Join-Path $RepoRoot "dist\$ExeName"
if (-not (Test-Path $ExePath)) {
    throw "dist\$ExeName not found. Run .\build_exe.ps1$(if ($Lite) { ' -Lite' }) first."
}

if ($CertThumbprint) {
    $Cert = Get-ChildItem "Cert:\CurrentUser\My\$CertThumbprint", "Cert:\LocalMachine\My\$CertThumbprint" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $Cert) {
        throw "Code-signing certificate '$CertThumbprint' not found in CurrentUser\My or LocalMachine\My."
    }
    Write-Host "Signing $ExePath..." -ForegroundColor Cyan
    $Sig = Set-AuthenticodeSignature -FilePath $ExePath -Certificate $Cert -TimestampServer "http://timestamp.digicert.com"
    if ($Sig.Status -ne "Valid") {
        throw "Code-signing failed with status: $($Sig.Status) ($($Sig.StatusMessage))"
    }
}

Write-Host "Running smoke test on dist\$ExeName..." -ForegroundColor Cyan
$env:QT_QPA_PLATFORM = "offscreen"
$p = Start-Process -FilePath $ExePath -ArgumentList $SmokeArgs -Wait -PassThru
if ($p.ExitCode -ne 0) {
    throw "$ExeName --smoke-test failed with exit code $($p.ExitCode)."
}

$ReleaseRoot = Join-Path $RepoRoot "release"
$StagingDir = Join-Path $ReleaseRoot "SoftHMI_Release"
if (Test-Path $StagingDir) {
    Remove-Item -Recurse -Force $StagingDir
}
New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null

Copy-Item $ExePath (Join-Path $StagingDir $ExeName)
foreach ($Doc in @("README.md", "CHANGELOG.md", "TODO.md")) {
    $DocPath = Join-Path $RepoRoot $Doc
    if (Test-Path $DocPath) {
        Copy-Item $DocPath (Join-Path $StagingDir $Doc)
    }
}
Copy-Item -Recurse (Join-Path $RepoRoot "sysmac_plc") (Join-Path $StagingDir "sysmac_plc")

$ToolsDest = Join-Path $StagingDir "tools"
New-Item -ItemType Directory -Path $ToolsDest -Force | Out-Null
foreach ($ToolName in @("plc_tag_checker.py", "smc2_tool.py")) {
    $ToolPath = Join-Path $RepoRoot "tools\$ToolName"
    if (Test-Path $ToolPath) {
        Copy-Item $ToolPath (Join-Path $ToolsDest $ToolName)
    }
}

$Stamp = Get-Date -Format "yyyyMMdd"
$ZipPath = Join-Path $ReleaseRoot "${ZipPrefix}_$Stamp.zip"
if (Test-Path $ZipPath) {
    Remove-Item -Force $ZipPath
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($StagingDir, $ZipPath)

$ZipSizeMB = [Math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "Release package created: $ZipPath ($ZipSizeMB MB)" -ForegroundColor Green
