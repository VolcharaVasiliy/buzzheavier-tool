param(
    [string]$ProjectRoot = $PSScriptRoot,
    [string]$PythonExe = "python",
    [string]$PyInstallerRoot = "",
    [string]$DistRoot = "",
    [string]$BuildRoot = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
}
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
if ([string]::IsNullOrWhiteSpace($BuildRoot)) {
    $BuildRoot = Join-Path $ProjectRoot "build"
}
if ([string]::IsNullOrWhiteSpace($DistRoot)) {
    $DistRoot = Join-Path $ProjectRoot "dist"
}
if ([string]::IsNullOrWhiteSpace($PyInstallerRoot)) {
    $PyInstallerRoot = Join-Path $BuildRoot "pyinstaller-tools"
}

function Ensure-Directory {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Path $Path | Out-Null
    }
}

function Test-Command {
    param([string]$Command)
    if (Test-Path -LiteralPath $Command) {
        return $true
    }
    return [bool](Get-Command $Command -ErrorAction SilentlyContinue)
}

if (-not (Test-Command -Command $PythonExe)) {
    throw "Python runtime not found: $PythonExe"
}

$MainScript = Join-Path $ProjectRoot "buzzheavier_gui.py"
$IconPath = Join-Path $ProjectRoot "assets\buzzheavier.ico"
$PyInstallerMain = Join-Path $PyInstallerRoot "PyInstaller\__main__.py"
$WebviewInit = Join-Path $PyInstallerRoot "webview\__init__.py"
$SpecRoot = Join-Path $BuildRoot "spec"
$PyInstallerWork = Join-Path $BuildRoot "pyinstaller"

Ensure-Directory -Path $PyInstallerRoot
Ensure-Directory -Path $DistRoot
Ensure-Directory -Path $BuildRoot
Ensure-Directory -Path $SpecRoot

$LegacyProxyWrapper = Join-Path $DistRoot "BuzzheavierTool-proxy.bat"
if (Test-Path -LiteralPath $LegacyProxyWrapper) {
    Remove-Item -LiteralPath $LegacyProxyWrapper -Force
}

if (-not (Test-Path -LiteralPath $PyInstallerMain) -or -not (Test-Path -LiteralPath $WebviewInit)) {
    $prevErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $PythonExe -m pip install --disable-pip-version-check --upgrade --target $PyInstallerRoot pyinstaller requests curl_cffi pywebview 2>&1 | ForEach-Object { "$_" }
    $pipExitCode = $LASTEXITCODE
    $ErrorActionPreference = $prevErrorAction

    if ($pipExitCode -ne 0) {
        throw "pip install failed with exit code $pipExitCode"
    }
}

$env:PYTHONPATH = $PyInstallerRoot

$prevErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"

& $PythonExe -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "BuzzheavierToolGUI" `
    --icon $IconPath `
    --add-data "$IconPath;assets" `
    --paths $ProjectRoot `
    --paths $PyInstallerRoot `
    --distpath $DistRoot `
    --workpath $PyInstallerWork `
    --specpath $SpecRoot `
    --collect-submodules requests `
    --collect-submodules curl_cffi `
    --collect-binaries curl_cffi `
    --collect-submodules urllib3 `
    --collect-submodules charset_normalizer `
    --collect-data certifi `
    --hidden-import buzzheavier_browser `
    --collect-all webview `
    --collect-submodules clr_loader `
    --collect-all pythonnet `
    $MainScript 2>&1 | ForEach-Object { "$_" }

$pyiExitCode = $LASTEXITCODE
$ErrorActionPreference = $prevErrorAction

if ($pyiExitCode -ne 0) {
    throw "PyInstaller failed with exit code $pyiExitCode"
}

Write-Host "Built:"
Write-Host "  $DistRoot\BuzzheavierToolGUI.exe"