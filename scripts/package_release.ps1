param(
    [switch]$SkipTests,
    [switch]$Lite,
    [switch]$UsbBench,
    [string]$CertThumbprint = "",
    [int]$TestTimeoutSec = 180,
    [int]$SmokeTimeoutSec = 45
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RepoRoot

function Invoke-ProcessWithTimeout {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$ArgumentList,
        [Parameter(Mandatory = $true)][int]$TimeoutSec,
        [Parameter(Mandatory = $true)][string]$Label,
        [switch]$NoNewWindow
    )

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $startParams = @{
        FilePath     = $FilePath
        ArgumentList = $ArgumentList
        PassThru     = $true
    }
    if ($NoNewWindow) { $startParams["NoNewWindow"] = $true }
    $proc = Start-Process @startParams
    $null = $proc.Handle
    $timeoutMs = [Math]::Max(1, $TimeoutSec) * 1000
    if (-not $proc.WaitForExit($timeoutMs)) {
        try { & taskkill /T /F /PID $proc.Id 2>$null | Out-Null } catch {}
        try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch {}
        throw "$Label timed out after ${TimeoutSec}s"
    }
    $proc.WaitForExit()
    $sw.Stop()
    return @{
        ExitCode   = $proc.ExitCode
        ElapsedSec = [Math]::Round($sw.Elapsed.TotalSeconds, 1)
    }
}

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

    Write-Host "Running full pytest suite (timeout ${TestTimeoutSec}s)..." -ForegroundColor Cyan
    $env:QT_QPA_PLATFORM = "offscreen"
    $testRes = Invoke-ProcessWithTimeout -FilePath $Python `
        -ArgumentList @("-m", "pytest", "-q") `
        -TimeoutSec $TestTimeoutSec `
        -Label "Pytest suite" `
        -NoNewWindow
    if ($testRes.ExitCode -ne 0) { throw "Pytest suite failed with exit code $($testRes.ExitCode)." }
    Write-Host "Pytest suite PASSED in $($testRes.ElapsedSec)s." -ForegroundColor Cyan
}

if ($UsbBench) {
    $ExeName = "SoftHMI-USB.exe"
    $SmokeArgs = @("--smoke-test")
    $ZipPrefix = "SoftHMI_USB_Release"
} elseif ($Lite) {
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
    $BuildFlag = if ($UsbBench) { " -UsbBench" } elseif ($Lite) { " -Lite" } else { "" }
    throw "dist\$ExeName not found. Run .\scripts\build_exe.ps1$BuildFlag first."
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

Write-Host "Running smoke test on dist\$ExeName (timeout ${SmokeTimeoutSec}s)..." -ForegroundColor Cyan
$env:QT_QPA_PLATFORM = "offscreen"
$smokeRes = Invoke-ProcessWithTimeout -FilePath $ExePath `
    -ArgumentList $SmokeArgs `
    -TimeoutSec $SmokeTimeoutSec `
    -Label "$ExeName --smoke-test"
if ($smokeRes.ExitCode -ne 0) {
    throw "$ExeName --smoke-test failed with exit code $($smokeRes.ExitCode)."
}
Write-Host "Smoke test PASSED in $($smokeRes.ElapsedSec)s." -ForegroundColor Cyan

$ReleaseRoot = Join-Path $RepoRoot "release"
$StagingDir = Join-Path $ReleaseRoot $(if ($UsbBench) { "SoftHMI_USB_Release" } else { "SoftHMI_Release" })
if (Test-Path $StagingDir) {
    Remove-Item -Recurse -Force $StagingDir
}
New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null

Copy-Item $ExePath (Join-Path $StagingDir $ExeName)
foreach ($Doc in @("README.md", "README.es.md", "CHANGELOG.md", "LICENSE", "SECURITY.md", "THIRD_PARTY_NOTICES.md")) {
    $DocPath = Join-Path $RepoRoot $Doc
    if (Test-Path $DocPath) {
        Copy-Item $DocPath (Join-Path $StagingDir $Doc)
    }
}
$DocsDest = Join-Path $StagingDir "docs"
New-Item -ItemType Directory -Path $DocsDest -Force | Out-Null
foreach ($SubDoc in @("TODO.md", "HARDWARE_RESEARCH.md")) {
    $SubDocPath = Join-Path $RepoRoot "docs\$SubDoc"
    if (Test-Path $SubDocPath) {
        Copy-Item $SubDocPath (Join-Path $DocsDest $SubDoc)
    }
}
Copy-Item -Recurse (Join-Path $RepoRoot "sysmac_plc") (Join-Path $StagingDir "sysmac_plc")

$ToolsDest = Join-Path $StagingDir "tools"
New-Item -ItemType Directory -Path $ToolsDest -Force | Out-Null
$ToolNames = if ($UsbBench) {
    @("README.md", "smc2_tool.py", "fins_diag_tool.py", "usb_direct_tool.py")
} else {
    @("README.md", "plc_tag_checker.py", "smc2_tool.py", "fins_diag_tool.py", "usb_direct_tool.py")
}
foreach ($ToolName in $ToolNames) {
    $ToolPath = Join-Path $RepoRoot "tools\$ToolName"
    if (Test-Path $ToolPath) {
        Copy-Item $ToolPath (Join-Path $ToolsDest $ToolName)
    }
}
$ToolDeps = if ($UsbBench) {
    @("app_paths.py", "tag_profiles.py", "fins_diag.py", "usb_discovery.py", "usb_transport.py", "g5_usb_direct.py", "plc_usb_direct.py", "winusb_installer.py", "smc2_reader.py", "g5_catalog.py", "drive_snapshots.py", "error_codes.py", "g5_decoders.py", "i18n.py")
} else {
    @("app_paths.py", "tag_profiles.py", "aphyt_patch.py", "plc_transport.py", "native_cip.py", "fins_diag.py", "usb_discovery.py", "usb_transport.py", "g5_usb_direct.py", "plc_usb_direct.py", "winusb_installer.py", "smc2_reader.py", "g5_catalog.py", "drive_snapshots.py", "error_codes.py", "g5_decoders.py", "i18n.py")
}
foreach ($ToolDep in $ToolDeps) {
    foreach ($SrcRoot in @("src", "src_usb")) {
        $DepPath = Join-Path $RepoRoot "$SrcRoot\$ToolDep"
        if (Test-Path $DepPath) {
            Copy-Item $DepPath (Join-Path $StagingDir $ToolDep)
            break
        }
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

$ChecksumPath = Join-Path $ReleaseRoot "SHA256SUMS.txt"
$HashTargets = @()
if (Test-Path (Join-Path $RepoRoot "dist")) {
    $HashTargets += Get-ChildItem (Join-Path $RepoRoot "dist") -Filter "*.exe" | Sort-Object Name
}
$HashTargets += Get-ChildItem $ReleaseRoot -Filter "*.zip" | Sort-Object Name
$SumLines = foreach ($Item in $HashTargets) {
    $Hash = (Get-FileHash -Path $Item.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$Hash  $($Item.Name)"
}
[System.IO.File]::WriteAllLines($ChecksumPath, [string[]]$SumLines, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Generated SHA-256 checksums: $ChecksumPath ($($SumLines.Count) entries)" -ForegroundColor Green
