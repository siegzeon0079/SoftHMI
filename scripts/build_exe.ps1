param(
    [switch]$Lite,
    [switch]$UsbBench,
    [switch]$Dev,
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

$savedEnv = @{
    SOFTHMI_LITE    = [Environment]::GetEnvironmentVariable("SOFTHMI_LITE", "Process")
    SOFTHMI_ONEDIR  = [Environment]::GetEnvironmentVariable("SOFTHMI_ONEDIR", "Process")
    QT_QPA_PLATFORM = [Environment]::GetEnvironmentVariable("QT_QPA_PLATFORM", "Process")
}

try {
    if ($UsbBench) {
        & .venv\Scripts\python.exe -c "import usb, libusb_package" 2>$null
        if ($LASTEXITCODE -ne 0 -and (Test-Path "requirements-usb.txt")) {
            Write-Host "Installing USB transport dependencies from requirements-usb.txt..."
            & .venv\Scripts\pip.exe install -r requirements-usb.txt
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
        $specFile = "scripts\SoftHMI-USB.spec"
        $exeName = "SoftHMI-USB.exe"
        $appName = "SoftHMI-USB"
        $smokeArgs = @("--smoke-test")
        $buildDescription = "standalone SoftHMI-USB.exe"
    } elseif ($Lite) {
        $env:SOFTHMI_LITE = "1"
        $specFile = "scripts\SoftHMI.spec"
        $exeName = "SoftHMI-Lite.exe"
        $appName = "SoftHMI-Lite"
        $smokeArgs = @("--smoke-test", "--no-designer-check")
        $buildDescription = "standalone SoftHMI-Lite.exe (without Qt Designer)"
    } else {
        $env:SOFTHMI_LITE = "0"
        $specFile = "scripts\SoftHMI.spec"
        $exeName = "SoftHMI.exe"
        $appName = "SoftHMI"
        $smokeArgs = @("--smoke-test")
        $buildDescription = "standalone SoftHMI.exe"
    }

    $env:SOFTHMI_ONEDIR = if ($Dev) { "1" } else { "0" }
    $distDir = if ($Dev) { Join-Path "dist" $appName } else { "dist" }
    $exeTarget = Join-Path $distDir $exeName
    $smokeTarget = if ($Dev) { ".\dist\$appName\$exeName" } else { ".\dist\$exeName" }
    if ($Dev) { $buildDescription = "developer onedir $appName" }
    Write-Host "Building $buildDescription..."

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
            Write-Error "$exeTarget is currently running or locked. Close the app first, then re-run .\scripts\build_exe.ps1."
            exit 1
        }
    }

    $buildRes = Invoke-ProcessWithTimeout -FilePath ".venv\Scripts\pyinstaller.exe" `
        -ArgumentList @("--noconfirm", "--clean", "--workpath", "build", "--distpath", "dist", $specFile) `
        -TimeoutSec $BuildTimeoutSec `
        -Label "PyInstaller build ($exeName)" `
        -NoNewWindow
    if ($buildRes.ExitCode -ne 0) { exit $buildRes.ExitCode }

    $exe = Get-Item $exeTarget
    $sizeMb = [math]::Round($exe.Length / 1MB, 2)
    if ($Dev) {
        $bundle = Get-ChildItem -LiteralPath $distDir -File -Recurse | Measure-Object -Property Length -Sum
        $bundleSizeMb = [math]::Round($bundle.Sum / 1MB, 2)
        Write-Host "Built onedir $($exe.Directory.FullName) ($bundleSizeMb MB across $($bundle.Count) files; launcher $sizeMb MB) in $($buildRes.ElapsedSec)s"
    } else {
        Write-Host "Built $($exe.FullName) ($sizeMb MB) in $($buildRes.ElapsedSec)s"
    }

    Write-Host "Running headless smoke test on $smokeTarget (timeout ${SmokeTimeoutSec}s)..."
    $env:QT_QPA_PLATFORM = "offscreen"
    $smokeRes = Invoke-ProcessWithTimeout -FilePath $smokeTarget `
        -ArgumentList $smokeArgs `
        -TimeoutSec $SmokeTimeoutSec `
        -Label "Smoke test ($exeName)"
    if ($smokeRes.ExitCode -ne 0) {
        Write-Error "Smoke test failed with exit code $($smokeRes.ExitCode)"
    }
    Write-Host "Smoke test PASSED in $($smokeRes.ElapsedSec)s (ExitCode: $($smokeRes.ExitCode))."
} finally {
    foreach ($key in $savedEnv.Keys) {
        $prev = $savedEnv[$key]
        if ($null -eq $prev) {
            Remove-Item "Env:$key" -ErrorAction SilentlyContinue
        } else {
            Set-Item "Env:$key" -Value $prev
        }
    }
}
exit 0
