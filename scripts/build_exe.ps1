param(
    [switch]$Lite,
    [switch]$UsbBench,
    [int]$BuildTimeoutSec = 300,
    [int]$SmokeTimeoutSec = 45
)

$ErrorActionPreference = "Stop"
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

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Virtual environment .venv not found. Run: python -m venv .venv; .venv\Scripts\pip.exe install -r requirements.txt"
}

if (-not (Test-Path ".venv\Scripts\pyinstaller.exe")) {
    Write-Host "Installing pinned PyInstaller from requirements-dev.txt into .venv..."
    & .venv\Scripts\pip.exe install -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if ($UsbBench) {
    & .venv\Scripts\python.exe -c "import usb, libusb_package" 2>$null
    if ($LASTEXITCODE -ne 0 -and (Test-Path "requirements-usb.txt")) {
        Write-Host "Installing USB transport dependencies from requirements-usb.txt..."
        & .venv\Scripts\pip.exe install -r requirements-usb.txt
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    $specFile = "scripts\SoftHMI-USB.spec"
    $exeName = "SoftHMI-USB.exe"
    $smokeArgs = @("--smoke-test")
    Write-Host "Building standalone SoftHMI-USB.exe..."
} elseif ($Lite) {
    $env:SOFTHMI_LITE = "1"
    $specFile = "scripts\SoftHMI.spec"
    $exeName = "SoftHMI-Lite.exe"
    $smokeArgs = @("--smoke-test", "--no-designer-check")
    Write-Host "Building standalone SoftHMI-Lite.exe (without Qt Designer)..."
} else {
    $env:SOFTHMI_LITE = "0"
    $specFile = "scripts\SoftHMI.spec"
    $exeName = "SoftHMI.exe"
    $smokeArgs = @("--smoke-test")
    Write-Host "Building standalone SoftHMI.exe..."
}

$exeTarget = Join-Path "dist" $exeName
if (Test-Path $exeTarget) {
    try {
        $fs = [System.IO.File]::Open(
            (Resolve-Path $exeTarget).Path,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::ReadWrite,
            [System.IO.FileShare]::None
        )
        $fs.Dispose()
    } catch {
        Write-Error "$exeTarget is currently running or locked. Close SoftHMI first, then re-run .\scripts\build_exe.ps1."
        exit 1
    }
}

$buildRes = Invoke-ProcessWithTimeout -FilePath ".venv\Scripts\pyinstaller.exe" `
    -ArgumentList @("--noconfirm", "--clean", "--workpath", "build", "--distpath", "dist", $specFile) `
    -TimeoutSec $BuildTimeoutSec `
    -Label "PyInstaller build ($exeName)" `
    -NoNewWindow
if ($buildRes.ExitCode -ne 0) { exit $buildRes.ExitCode }

$exe = Get-Item "dist\$exeName"
$sizeMb = [math]::Round($exe.Length / 1MB, 2)
Write-Host "Built $($exe.FullName) ($sizeMb MB) in $($buildRes.ElapsedSec)s"

Write-Host "Running headless smoke test on dist\$exeName (timeout ${SmokeTimeoutSec}s)..."
$env:QT_QPA_PLATFORM = "offscreen"
$smokeRes = Invoke-ProcessWithTimeout -FilePath ".\dist\$exeName" `
    -ArgumentList $smokeArgs `
    -TimeoutSec $SmokeTimeoutSec `
    -Label "Smoke test ($exeName)"
if ($smokeRes.ExitCode -ne 0) {
    Write-Error "Smoke test failed with exit code $($smokeRes.ExitCode)"
}
Write-Host "Smoke test PASSED in $($smokeRes.ElapsedSec)s (ExitCode: $($smokeRes.ExitCode))."
exit 0
