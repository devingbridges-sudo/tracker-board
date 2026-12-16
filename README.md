# Tracker Board

> **Language:** Español · [English Installation & Setup](#english-installation--setup)

Pizarra de corcho local + servidor **MCP** (Model Context Protocol) de acceso directo para visualizar hojas de ruta, árboles de tareas con hilos rojos y un sistema de progreso emergente tipo RPG — **sin castigos, sin Docker y con una sola dependencia (`mcp`)**.

Pensado para trabajar con múltiples IAs (Antigravity, Claude Code, Codex, Cursor) sobre un mismo proyecto sin perder el hilo visual de dónde estás parado ni qué frente necesita atención.

## Vista previa

![Pizarra de corcho con hilos rojos y pila de completadas](docs/corkboard.jpg)

![Hoja de avance con polígono de madurez emergente, medallas y bitácora](docs/progress-radar.jpg)

## Características principales

- **Pizarra de Corcho & Hilos Rojos**: sticky notes arrastrables (posiciones persistentes en SQLite WAL), hilos rojos de dependencia (`depends_on`) estilo *Skill Tree* y vista alternativa en **Columnas** (`Pendiente`, `En curso`, `Bloqueado`, `Completado`).
- **Pila física de completadas + Bitácora de Logros**: el corcho se mantiene despejado mostrando solo lo activo; las tareas cerradas se apilan en un mazo verde en la esquina y quedan registradas cronológicamente en la Bitácora.
- **Hoja Resumen del Proyecto**: clic en el proyecto activo para ver KPIs y una checklist rápida de tareas abiertas sin recorrer toda la pizarra.
- **Subproyectos / Frentes opcionales**: separadores de 1 nivel dentro de un mismo proyecto para seguir frentes paralelos.
- **Polígono de Madurez emergente (0–99 tipo PES)**:
  - Cada proyecto empieza limpio (cero stats impuestos). Los ejes emergen de las conversaciones y del trabajo real.
  - Distingue **ejes Base (`●`)**, **ejes De clase (`◆`)** propios del tipo de proyecto y **Pasivas consolidadas (`✦`)** cuando un eje ya maduró.
  - Soporta recalibración bidireccional (`0–99`) y **ascensos de nivel (`Nv. 1 → Nv. 2`)** cuando sube la ambición o el alcance de un proyecto.
- **Perfil Global · Autodescubrimiento**: sintetiza logros y stats entre todos tus proyectos para descubrir patrones transversales del desarrollador o equipo.
- **MCP eficiente en tokens**: guardado en lote (`save_tasks`) y `get_board` compacto (omite tareas cerradas y coordenadas visuales por defecto).

## Instalación rápida en Windows

Requiere **Python 3.11+** y Microsoft Edge o Google Chrome (para la ventana de escritorio).

**Opción 1 — Sin terminal (ZIP + doble clic):**
1. Pulsa el botón verde **`Code` → `Download ZIP`** en GitHub y descomprime la carpeta.
2. Abre la carpeta descomprimida y haz **doble clic en `instalar.bat`**.
3. Espera unos segundos: el instalador creará `.venv`, instalará `mcp`, pondrá el acceso directo **Tracker Board** en tu Escritorio y dejará en pantalla el bloque JSON listo para copiar a tu cliente MCP.

**Opción 2 — Con Git (PowerShell):**

```powershell
git clone https://github.com/devingbridges-sudo/tracker-board.git
cd tracker-board
powershell -ExecutionPolicy Bypass -File .\instalar.ps1
```

### Instalación manual

```powershell
python -m venv .venv
& .venv/Scripts/python.exe -m pip install -r requirements.txt
& .venv/Scripts/python.exe server.py --check
& .venv/Scripts/python.exe server.py --print-config
& .venv/Scripts/pythonw.exe desktop.py
```

## Conectar con Antigravity o Claude Code (MCP)

Copia el JSON impreso por `server.py --print-config` (o desde el botón **`{ } MCP`** dentro de la app) y pégalo dentro de `mcpServers`:

- **Antigravity**: `%USERPROFILE%\.gemini\config\mcp_config.json`
- **Claude Code**: `.mcp.json` en la raíz del proyecto (o configuración global de Claude Code)

Los datos se guardan por defecto en `%LOCALAPPDATA%\tracker-board\tracker.sqlite3` (SQLite WAL, fuera de carpetas sincronizadas como OneDrive). Puedes cambiar la ubicación con `--data-dir`.

## Herramientas MCP incluidas

- `list_projects`, `create_project`, `get_board`
- `save_task`, `save_tasks` (en lote), `move_task`, `delete_task`
- `save_subproject`, `archive_subproject`
- `save_stat`, `archive_stat`, `save_medal`
- `get_global_profile`, `save_global_stat`, `archive_global_stat`

## Pruebas automatizadas

```powershell
& .venv/Scripts/python.exe -m unittest -v
```

## Licencia

MIT — ver [LICENSE](LICENSE).

---

## English Installation & Setup

A local-first **corkboard task tracker** and direct-access **MCP server** (Model Context Protocol) with draggable sticky notes, red dependency threads, a completed-task stack, and an emergent RPG maturity radar (`0–99`) — **100% local, zero Docker, single dependency (`mcp`)**.

### Quick Install (Windows)

Requires **Python 3.11+** and Microsoft Edge or Google Chrome (for the local app window).

**Option 1 — No terminal (ZIP + double-click):**
1. Click the green **`Code` → `Download ZIP`** button on GitHub and extract the folder.
2. Open the extracted folder and **double-click `instalar.bat`**.
3. Wait a few seconds: it creates `.venv`, installs `mcp`, verifies the SQLite WAL database, creates a **Tracker Board** Desktop shortcut, and leaves the ready-to-paste `mcpServers` JSON on screen.

**Option 2 — With Git (PowerShell):**

```powershell
git clone https://github.com/devingbridges-sudo/tracker-board.git
cd tracker-board
powershell -ExecutionPolicy Bypass -File .\instalar.ps1
```

### Manual Install (Windows, macOS & Linux)

**Windows (PowerShell):**

```powershell
python -m venv .venv
& .venv/Scripts/python.exe -m pip install -r requirements.txt
& .venv/Scripts/python.exe server.py --check
& .venv/Scripts/python.exe server.py --print-config
& .venv/Scripts/pythonw.exe desktop.py
```

**macOS / Linux:**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py --check
.venv/bin/python server.py --print-config
.venv/bin/python desktop.py
```

### Connect to Your AI Client (MCP)

Copy the JSON output from `server.py --print-config` (or click the **`{ } MCP`** button inside the app) and merge it into `mcpServers`:

- **Antigravity**: `~/.gemini/config/mcp_config.json` (on Windows: `%USERPROFILE%\.gemini\config\mcp_config.json`)
- **Claude Code**: `.mcp.json` in your project root (or global Claude Code MCP config)

Restart your AI client or open a new session to load the `tracker-board` tools.

Data is stored locally in `%LOCALAPPDATA%\tracker-board\tracker.sqlite3` on Windows (or `./data/tracker.sqlite3` on macOS/Linux). Override with `--data-dir <path>`.

### Run Tests

```bash
.venv/bin/python -m unittest -v          # macOS / Linux
```

```powershell
& .venv/Scripts/python.exe -m unittest -v # Windows
```

### License

MIT — see [LICENSE](LICENSE).

