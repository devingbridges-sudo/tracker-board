$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
    throw 'No se pudo localizar el Escritorio de Windows.'
}

$python = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '.venv/Scripts/pythonw.exe')).Path
$application = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'desktop.py')).Path
$destination = Join-Path $desktop 'Tracker Board.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($destination)
$arguments = '"' + $application + '"'

$shortcut.TargetPath = $python
$shortcut.Arguments = $arguments
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.Description = 'Pizarra de corcho, árboles de tareas y avance emergente con MCP'
$shortcut.Save()
Write-Output $destination
