$ErrorActionPreference = 'Stop'

Write-Host "==> Instalando Tracker Board..." -ForegroundColor Cyan

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "No se encontró Python en PATH. Instala Python 3.11 o superior desde https://www.python.org/downloads/"
}

Push-Location $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath '.venv')) {
        Write-Host "==> Creando entorno virtual (.venv)..."
        python -m venv .venv
    }

    $py = (Resolve-Path -LiteralPath '.venv/Scripts/python.exe').Path
    Write-Host "==> Instalando dependencias..."
    & $py -m pip install -q -r requirements.txt

    Write-Host "==> Verificando almacén SQLite..."
    & $py server.py --check | Out-Null

    Write-Host "==> Creando acceso directo en el Escritorio..."
    powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'crear-acceso.ps1') | Out-Null

    Write-Host ""
    Write-Host "Tracker Board instalado correctamente." -ForegroundColor Green
    Write-Host "Agrega este bloque dentro de mcpServers en tu cliente MCP (Antigravity / Claude Code):" -ForegroundColor Yellow
    Write-Host ""
    & $py server.py --print-config
} finally {
    Pop-Location
}
