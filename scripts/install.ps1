<#
.SYNOPSIS
  Installs Printglot for the current user. No administrator rights and no drivers are needed.

.DESCRIPTION
  Makes a private Python environment in the .printglot folder of your user folder, installs this folder
  into it, starts the service, and starts it again at every sign-in.

.PARAMETER ThisComputerOnly
  Do not let phones and other computers on the network print.

.PARAMETER Uninstall
  Remove the program. Your list of printers is kept unless you also give -DeleteSettings.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\install.ps1
#>
[CmdletBinding()]
param(
    [switch]$ThisComputerOnly,
    [switch]$Uninstall,
    [switch]$DeleteSettings
)

$ErrorActionPreference = 'Stop'
# Not under AppData: Python from the Microsoft Store writes there to a private copy that other programs cannot see.
$Base = Join-Path $env:USERPROFILE '.printglot'
$App = Join-Path $Base 'app'
$Startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Printglot.lnk'
$Menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Printglot.url'
# This folder is on every user's PATH, so the command works in any terminal.
$Command = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\printglot.cmd'
$Source = Split-Path -Parent $PSScriptRoot

function Stop-Here([string]$Message) {
    Write-Host $Message -ForegroundColor Red
    exit 1
}

function Stop-Printglot {
    Get-Process -Name pythonw, python -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($App, [StringComparison]::OrdinalIgnoreCase) } |
        Stop-Process -Force
}

function Test-Printglot {
    $Client = New-Object Net.Sockets.TcpClient
    try { $Client.Connect('127.0.0.1', 8631); return $true } catch { return $false } finally { $Client.Close() }
}

function Find-Python {
    # Windows PowerShell treats anything a program writes to its error stream as an error of its own, and the
    # stand-in that only opens the Microsoft Store does write there. It must not end the search.
    $ErrorActionPreference = 'Continue'
    foreach ($Try in @(@('py', '-3'), @('python'), @('python3'))) {
        $Exe = Get-Command $Try[0] -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $Exe) { continue }
        $Rest = @($Try | Select-Object -Skip 1)
        $Said = & $Exe.Source @Rest -c 'import sys; print(sys.executable if sys.version_info >= (3, 9) else str())' 2>$null
        $Path = "$(@($Said) | Select-Object -Last 1)".Trim()
        if ($LASTEXITCODE -eq 0 -and $Path -and (Test-Path -LiteralPath $Path)) { return $Path }
    }
}

if ($Uninstall) {
    Stop-Printglot
    foreach ($Item in $Startup, $Menu, $Command, $App, (Join-Path $Base 'spool')) {
        if (Test-Path -LiteralPath $Item) { Remove-Item -LiteralPath $Item -Recurse -Force }
    }
    if ($DeleteSettings -and (Test-Path -LiteralPath $Base)) { Remove-Item -LiteralPath $Base -Recurse -Force }
    Write-Host 'Printglot is removed.'
    return
}

$Python = Find-Python
if (-not $Python) {
    Stop-Here 'Printglot needs Python 3.9 or newer. Install it from https://www.python.org/downloads/ and run this again.'
}

Stop-Printglot
Write-Host "Using $Python"
& $Python -m venv $App
if ($LASTEXITCODE -ne 0) { Stop-Here 'Python could not make its environment. The lines above say why.' }
$Private = Join-Path $App 'Scripts\python.exe'
Write-Host 'Installing. This takes a minute.'
& $Private -m pip install --quiet --disable-pip-version-check --upgrade $Source
if ($LASTEXITCODE -ne 0) { Stop-Here 'The installation failed. The lines above say why.' }

$Quiet = Join-Path $App 'Scripts\pythonw.exe'
$Arguments = '-m printglot serve'
if (-not $ThisComputerOnly) { $Arguments += ' --share' }

$Shell = New-Object -ComObject WScript.Shell
$Link = $Shell.CreateShortcut($Startup)
$Link.TargetPath = $Quiet
$Link.Arguments = $Arguments
$Link.WorkingDirectory = $Base
$Link.Description = 'Printglot print service'
$Link.Save()
Set-Content -LiteralPath $Menu -Value "[InternetShortcut]`r`nURL=http://localhost:8631/" -Encoding ASCII
if (Test-Path -LiteralPath (Split-Path -Parent $Command)) {
    Set-Content -LiteralPath $Command -Value '@"%USERPROFILE%\.printglot\app\Scripts\printglot.exe" %*' -Encoding ASCII
}
$Typed = if (Get-Command printglot -ErrorAction SilentlyContinue) { 'printglot' } else { "& '$Private' -m printglot" }

if (-not $ThisComputerOnly) {
    Write-Host 'If Windows asks whether Python may use the network, allow private networks only.'
}
$Service = Start-Process -FilePath $Quiet -ArgumentList $Arguments -WorkingDirectory $Base -PassThru
$Until = (Get-Date).AddSeconds(60)
while (-not (Test-Printglot)) {
    if ($Service.HasExited -or (Get-Date) -gt $Until) {
        Stop-Here "Printglot is installed but did not start. To see why, run:  $Typed serve"
    }
    Start-Sleep -Milliseconds 500
}

Write-Host ''
Write-Host 'Printglot is running, and starts again when you sign in.'
Write-Host 'Control page: http://localhost:8631   (also in the Start menu)'
Write-Host "Command line: $Typed --help"
Start-Process 'http://localhost:8631/'
