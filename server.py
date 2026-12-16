"""Direct-access stdio MCP server for Tracker Board."""

import argparse
import json
import sys
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from tracker import TrackerError, TrackerStore, compact_json, default_data_dir


RULES = """Usa Tracker Board para dar seguimiento visual a los proyectos del usuario
como una pizarra de corcho con árboles de tareas, ejes/stats emergentes y medallas.

PRINCIPIOS CLAVE:
- Cero castigos: esta es una herramienta de apoyo y evidencia de progreso, nunca punitiva.
- Macro sobre micro: registra hitos, bloques de trabajo y entregables reales, no micro-tareas triviales.
- Todo emerge del trabajo: NO inventes ni impongas stats genéricos en proyectos vacíos.

CUÁNDO LEER Y CÓMO IDENTIFICAR EL PROYECTO:
- Al iniciar una sesión o acordar el foco de trabajo, llama list_projects y cruza el nombre
  con el workspace activo o el proyecto que mencionó el usuario, luego llama get_board(project)
  para ver qué está en curso (doing), bloqueado, qué ramas existen y el avance actual.
- Si el proyecto es ambiguo (no hay workspace claro ni proyecto mencionado, o se habla de varios),
  NUNCA adivines ni escribas en un proyecto al azar: pregunta en una línea en qué proyecto
  anotar las tareas antes de guardar.

CUÁNDO ACTUALIZAR PROACTIVAMENTE (sin esperar a que el usuario lo pida):
- Al acordar el alcance de la sesión: crea o mueve las tareas elegidas a status="doing".
  Cuando debas crear o actualizar 2 o más tareas a la vez, usa save_tasks en un solo lote
  en lugar de llamar save_task repetidamente.
- Al terminar un bloque o entregable verificado: muévelo a status="done" y actualiza su checklist.
- Al detectar un bloqueo real: muévelo a status="blocked" explicando brevemente el motivo en summary.
- Cuando uses dependencias (depends_on), conéctalas para que la pizarra dibuje el árbol de hilos rojos.
- Avisa en una línea breve cuando actualices el tablero (ej. "Actualizado en Tracker Board: T-ABC123 → done").

STATS EMERGENTES (CAPACIDADES TIPO PES) Y MEDALLAS:
- Si get_board devuelve stat_inference_hint o notas un área clara emergiendo del trabajo real,
  PROPÓN al usuario crear ese stat (y opcionalmente una medalla) en vez de imponerlo en silencio.
- REGLA DE NOMBRADO (muy importante): nombra cada stat como 1 CUALIDAD ATÓMICA (1–2 palabras,
  nunca mezcles "X y Y", ni uses etapas/hitos como ejes) nacida de las fricciones y prioridades
  reales de las conversaciones. Distingue con role:
  · role="base": cualidad comparable entre proyectos (ej. Programación, Diseño, Experiencia).
  · role="class": stat especial propio de la "clase" de este proyecto (ej. Formalización o
    Exposición en una app de tienda; Fluidez o Portabilidad en una herramienta MCP).
  · role="passive": cristaliza un eje ya maduro como pasiva consolidada fuera del polígono para
    liberar espacio a nuevos vértices cuando el proyecto muta de fase.
- Cada stat mide madurez/desarrollo en escala 0–99 (0–25 Inicial · 26–50 Funcional ·
  51–75 Sólido · 76–99 Pulido). Si no pasas maturity, se estima automáticamente por proporción
  de tareas; al cerrar un hito importante, puedes calibrar maturity (0–99) con el usuario.
- RECALIBRACIÓN EN AMBAS DIRECCIONES Y ASCENSO DE NIVEL (tier): Si cambia el alcance o la
  ambición de un proyecto (p. ej. pasar de compartir con cercanos a comercializar en Play Store),
  un 99 anterior deja de representar el nuevo estándar. Recalibra maturity en ambas direcciones
  o asciende el eje a tier+1 (ej. Nv.1 → Nv.2 con tier_label="Play Store") para reflejar el
  salto de ambición sin perder el mérito anterior.
- Si el usuario cambia de prioridades, renombra o archiva stats con archive_stat sin miedo.

PERFIL GLOBAL (AUTODESCUBRIMIENTO ENTRE PROYECTOS):
- Usa get_global_profile para mirar todos los proyectos, logros y stats en conjunto.
- Igual que con los stats de proyecto, NO inventes rasgos globales de antemano. Cuando notes
  patrones que se repiten entre proyectos (p. ej. "Vendedor", "Artesano UI", "Arquitecto MCP")
  o aparezca global_inference_hint, PROPÓN al usuario crear o enriquecer un stat global con
  save_global_stat vinculando los stats de proyectos (linked_stats) o evidencia transversal."""

Status = Literal["todo", "doing", "blocked", "done"]
Kind = Literal["milestone", "quest", "side_quest", "idea"]
StatRole = Literal["base", "class", "passive"]
Color = Literal["yellow", "orange", "pink", "mint", "blue", "purple"]
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def make_server(store: TrackerStore):
    server = FastMCP("tracker-board", instructions=RULES)

    def reply(operation, *args, **kwargs):
        try:
            result = getattr(store, operation)(*args, **kwargs)
        except TrackerError as error:
            result = error.payload
        return compact_json(result)

    @server.tool(annotations=READ_ONLY, structured_output=False)
    def list_projects(include_archived: bool = False) -> str:
        """Lista los proyectos registrados en Tracker Board y su conteo de tareas."""
        return reply("list_projects", include_archived=include_archived)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def create_project(name: str, subtitle: str = "", project_id: str | None = None) -> str:
        """Crea un proyecto nuevo en Tracker Board (inicia limpio, sin stats impuestos)."""
        return reply("create_project", name, subtitle=subtitle, project_id=project_id)

    @server.tool(annotations=READ_ONLY, structured_output=False)
    def get_board(project: str, subproject: str | None = None, include_done: bool = False) -> str:
        """Consulta el tablero de un proyecto (compacto para ahorrar tokens: por defecto solo tareas activas; usa include_done=true para incluir completadas)."""
        try:
            board = store.get_board(project, subproject=subproject)
            tasks = board["tasks"] if include_done else [t for t in board["tasks"] if t["status"] != "done"]
            compact_tasks = [
                {
                    "id": t["id"],
                    "title": t["title"],
                    "status": t["status"],
                    "kind": t["kind"],
                    "xp": t["xp"],
                    **({"subproject": t["subproject_id"]} if t.get("subproject_id") else {}),
                    **({"summary": t["summary"]} if t.get("summary") else {}),
                    **({"stat_ids": t["stat_ids"]} if t.get("stat_ids") else {}),
                    **({"depends_on": t["depends_on"]} if t.get("depends_on") else {}),
                    **({"checklist": t["checklist"]} if t.get("checklist") else {}),
                }
                for t in tasks
            ]
            board["tasks"] = compact_tasks
            if not include_done:
                board["done_omitted"] = board["summary"]["done"]
            return compact_json(board)
        except TrackerError as error:
            return compact_json(error.payload)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def save_subproject(project: str, id: str, name: str, color: str | None = None) -> str:
        """Crea o actualiza un subproyecto/frente opcional dentro de un proyecto (1 nivel)."""
        return reply("save_subproject", project, id, name, color=color)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def archive_subproject(project: str, id: str, archived: bool = True) -> str:
        """Archiva o reactiva un subproyecto sin borrar sus tareas."""
        return reply("archive_subproject", project, id, archived=archived)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def save_task(
        project: str,
        title: str,
        status: Status = "todo",
        kind: Kind = "quest",
        summary: str = "",
        xp: int = 25,
        stat_ids: list[str] | None = None,
        depends_on: list[str] | None = None,
        checklist: list[dict | str] | None = None,
        color: Color | None = None,
        subproject: str | None = None,
        task_id: str | None = None,
    ) -> str:
        """Crea o actualiza una tarjeta en la pizarra. stat_ids, depends_on y subproject son opcionales."""
        return reply(
            "save_task",
            project,
            title,
            status=status,
            kind=kind,
            summary=summary,
            xp=xp,
            stat_ids=stat_ids,
            depends_on=depends_on,
            checklist=checklist,
            color=color,
            subproject_id=subproject,
            task_id=task_id,
        )

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def save_tasks(project: str, tasks: list[dict]) -> str:
        """Crea o actualiza varias tareas (1 a 30) en una sola llamada. Cada item acepta title y opcionalmente status, kind, summary, xp, stat_ids, depends_on, checklist, color, subproject, task_id."""
        return reply("save_tasks", project, tasks)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def move_task(
        project: str,
        task_id: str,
        status: Status | None = None,
        checklist: list[dict | str] | None = None,
        stat_ids: list[str] | None = None,
        subproject: str | None = None,
    ) -> str:
        """Cambia el estado (todo/doing/blocked/done), checklist, stats o subproyecto de una tarea."""
        kwargs = {"status": status, "checklist": checklist, "stat_ids": stat_ids}
        if subproject is not None:
            kwargs["subproject_id"] = subproject
        return reply("move_task", project, task_id, **kwargs)

    @server.tool(annotations=ToolAnnotations(destructiveHint=True, openWorldHint=False),
                 structured_output=False)
    def delete_task(project: str, task_id: str) -> str:
        """Elimina una tarea de la pizarra."""
        return reply("delete_task", project, task_id)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def save_stat(
        project: str,
        id: str,
        name: str,
        description: str = "",
        color: str | None = None,
        target_xp: int = 100,
        maturity: int | None = None,
        tier: int | None = None,
        tier_label: str | None = None,
        role: StatRole | None = None,
    ) -> str:
        """Crea o actualiza un eje/stat emergente (1 cualidad atómica). role: base, class (especial del tipo de proyecto) o passive (cristalizado). maturity (0-99) y tier (1-10) son opcionales."""
        kwargs = {"description": description, "color": color, "target_xp": target_xp}
        if maturity is not None:
            kwargs["maturity"] = maturity
        if tier is not None:
            kwargs["tier"] = tier
        if tier_label is not None:
            kwargs["tier_label"] = tier_label
        if role is not None:
            kwargs["role"] = role
        return reply("save_stat", project, id, name, **kwargs)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def archive_stat(project: str, id: str, archived: bool = True) -> str:
        """Archiva o reactiva un stat de un proyecto sin perder las tareas completadas."""
        return reply("archive_stat", project, id, archived=archived)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def save_medal(
        project: str,
        id: str,
        title: str,
        criteria: str = "",
        stat_id: str | None = None,
        unlocked: bool = False,
    ) -> str:
        """Crea, actualiza o desbloquea una medalla/logro concreto del proyecto."""
        return reply(
            "save_medal",
            project,
            id,
            title,
            criteria=criteria,
            stat_id=stat_id,
            unlocked=unlocked,
        )

    @server.tool(annotations=READ_ONLY, structured_output=False)
    def get_global_profile() -> str:
        """Analiza todos los proyectos, stats y logros acumulados para el perfil global de autodescubrimiento."""
        return reply("get_global_profile")

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def save_global_stat(
        id: str,
        name: str,
        description: str = "",
        color: str | None = None,
        target_xp: int = 250,
        maturity: int | None = None,
        tier: int | None = None,
        tier_label: str | None = None,
        linked_stats: list[dict | str] | None = None,
        evidence: list[dict | str] | None = None,
    ) -> str:
        """Crea o actualiza un stat global del desarrollador/equipo vinculando stats entre proyectos o evidencia. maturity (0-99), tier (1-10) y tier_label son opcionales."""
        kwargs = {
            "description": description,
            "color": color,
            "target_xp": target_xp,
            "linked_stats": linked_stats,
            "evidence": evidence,
        }
        if maturity is not None:
            kwargs["maturity"] = maturity
        if tier is not None:
            kwargs["tier"] = tier
        if tier_label is not None:
            kwargs["tier_label"] = tier_label
        return reply("save_global_stat", id, name, **kwargs)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, openWorldHint=False),
                 structured_output=False)
    def archive_global_stat(id: str, archived: bool = True) -> str:
        """Archiva o reactiva un stat global del perfil de autodescubrimiento."""
        return reply("archive_global_stat", id, archived=archived)

    return server


def main():
    script = Path(__file__).resolve()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=default_data_dir(script.parent))
    parser.add_argument("--print-config", action="store_true", help="Imprime JSON MCP para clientes.")
    parser.add_argument("--check", action="store_true", help="Verifica el almacén SQLite.")
    args = parser.parse_args()

    if args.print_config:
        config = {
            "mcpServers": {
                "tracker-board": {
                    "command": sys.executable,
                    "args": [str(script), "--data-dir", str(args.data_dir.resolve())],
                }
            }
        }
        print(json.dumps(config, indent=2))
        return

    store = TrackerStore(args.data_dir)
    if args.check:
        print(compact_json({"projects": store.list_projects()}))
        return

    make_server(store).run(transport="stdio")


if __name__ == "__main__":
    main()
