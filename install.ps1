[CmdletBinding()]
param(
    [switch] $Update,
    [switch] $Dev,
    [switch] $ArmTests,
    [string] $Client,
    [string] $Workspace = $PSScriptRoot,
    [string] $Venv = (Join-Path $PSScriptRoot ".venv")
)
$ErrorActionPreference = "Stop"
function Assert-M3CommandSuccess([string] $Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed with exit code $LASTEXITCODE" }
}
$PythonCommand = "python"
$PythonArguments = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonCommand = "py"
    $PythonArguments = @("-3")
} elseif (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Install Python 3.10 or newer first."
}
& $PythonCommand @PythonArguments -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)"
Assert-M3CommandSuccess "Python 3.10+ check"
if ((Test-Path -LiteralPath $Venv) -and -not (Test-Path -LiteralPath (Join-Path $Venv 'pyvenv.cfg'))) {
    throw "Refusing to replace a non-venv directory at $Venv"
}
$Python = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    & $PythonCommand @PythonArguments -m venv $Venv
    Assert-M3CommandSuccess "Creating local environment"
}
$InstallTarget = $PSScriptRoot
$InstallFlags = @()
if ($Update) { $InstallFlags += "--upgrade" }
if ($ArmTests) { $InstallTarget += "[test,arm]" }
elseif ($Dev) { $InstallTarget += "[test]" }
if ($Dev -or $ArmTests) { $InstallFlags += "--editable" }
& $Python -m pip install @InstallFlags $InstallTarget
Assert-M3CommandSuccess "Installing 3ds-mcp"
$Cli = Join-Path $Venv "Scripts\3ds-mcp.exe"
& $Cli doctor --offline --workspace $Workspace
Assert-M3CommandSuccess "Checking dependencies"
if ($Client) {
    & $Cli configure $Client --workspace $Workspace
    Assert-M3CommandSuccess "Registering stdio server"
}
Write-Output "To pair, run & '$Cli' pair --ip YOUR_CONSOLE_IP"
Write-Output "For a stdio client entry run & '$Cli' entry --workspace '$Workspace'"
