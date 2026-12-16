"""Local SQLite WAL store and emergent RPG progress engine for Tracker Board."""

import json
import os
import re
import secrets
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
STATUSES = ("todo", "doing", "blocked", "done")
KINDS = ("milestone", "quest", "side_quest", "idea")
STAT_ROLES = ("base", "class", "passive")
COLORS = ("yellow", "orange", "pink", "mint", "blue", "purple")
DEFAULT_KIND_COLOR = {
    "milestone": "orange",
    "quest": "yellow",
    "side_quest": "mint",
    "idea": "purple",
}
STAT_PALETTE = ("#C82829", "#2E7D5B", "#2D6CDF", "#C47D18", "#7A42B8", "#B84A62")


class TrackerError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.payload = {"error": code, "message": message, **details}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def slugify(value, prefix="item"):
    ascii_name = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:50].rstrip("-")
    return slug or f"{prefix}-{secrets.token_hex(3)}"


def field(value, name, maximum, *, required=True, multiline=False):
    text = (value or "").strip()
    if required and not text:
        raise TrackerError("invalid_field", f"{name} es obligatorio.")
    if len(text) > maximum or (not multiline and len(text.splitlines()) > 1):
        raise TrackerError("invalid_field", f"{name} admite hasta {maximum} caracteres.")
    return text


def default_data_dir(base_dir):
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "tracker-board"
    return Path(base_dir).resolve() / "data"


class TrackerStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "tracker.sqlite3"
        with self.transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    subtitle TEXT NOT NULL DEFAULT '',
                    archived_at TEXT,
                    created_at TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS stats (
                    id TEXT NOT NULL,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#C82829',
                    target_xp INTEGER NOT NULL DEFAULT 100,
                    maturity INTEGER,
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, id)
                )
            """)
            stat_cols = {row["name"] for row in db.execute("PRAGMA table_info(stats)")}
            if "maturity" not in stat_cols:
                db.execute("ALTER TABLE stats ADD COLUMN maturity INTEGER")
            if "tier" not in stat_cols:
                db.execute("ALTER TABLE stats ADD COLUMN tier INTEGER NOT NULL DEFAULT 1")
            if "tier_label" not in stat_cols:
                db.execute("ALTER TABLE stats ADD COLUMN tier_label TEXT NOT NULL DEFAULT ''")
            if "role" not in stat_cols:
                db.execute("ALTER TABLE stats ADD COLUMN role TEXT NOT NULL DEFAULT 'base'")
            db.execute("""
                CREATE TABLE IF NOT EXISTS subprojects (
                    id TEXT NOT NULL,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    color TEXT NOT NULL DEFAULT '#2D6CDF',
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, id)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    subproject_id TEXT,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'todo',
                    kind TEXT NOT NULL DEFAULT 'quest',
                    xp INTEGER NOT NULL DEFAULT 25,
                    stat_ids TEXT NOT NULL DEFAULT '[]',
                    depends_on TEXT NOT NULL DEFAULT '[]',
                    checklist TEXT NOT NULL DEFAULT '[]',
                    pos_x REAL,
                    pos_y REAL,
                    rot REAL,
                    color TEXT NOT NULL DEFAULT 'yellow',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT
                )
            """)
            task_cols = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "subproject_id" not in task_cols:
                db.execute("ALTER TABLE tasks ADD COLUMN subproject_id TEXT")
            db.execute("""
                CREATE TABLE IF NOT EXISTS medals (
                    id TEXT NOT NULL,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    criteria TEXT NOT NULL DEFAULT '',
                    stat_id TEXT,
                    unlocked_at TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, id)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS global_stats (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#C82829',
                    target_xp INTEGER NOT NULL DEFAULT 250,
                    maturity INTEGER,
                    linked_stats TEXT NOT NULL DEFAULT '[]',
                    evidence TEXT NOT NULL DEFAULT '[]',
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
            """)
            gstat_cols = {row["name"] for row in db.execute("PRAGMA table_info(global_stats)")}
            if "maturity" not in gstat_cols:
                db.execute("ALTER TABLE global_stats ADD COLUMN maturity INTEGER")
            if "tier" not in gstat_cols:
                db.execute("ALTER TABLE global_stats ADD COLUMN tier INTEGER NOT NULL DEFAULT 1")
            if "tier_label" not in gstat_cols:
                db.execute("ALTER TABLE global_stats ADD COLUMN tier_label TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA busy_timeout = 10000")
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _require_project(db, project_id):
        row = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise TrackerError("unknown_project", f"Proyecto '{project_id}' no encontrado.")
        return row

    def list_projects(self, include_archived=False):
        with self.transaction() as db:
            where = "" if include_archived else "WHERE p.archived_at IS NULL"
            rows = db.execute(f"""
                SELECT p.*,
                       (SELECT count(*) FROM tasks t WHERE t.project_id = p.id) AS total_tasks,
                       (SELECT count(*) FROM tasks t WHERE t.project_id = p.id AND t.status = 'doing') AS doing_tasks,
                       (SELECT count(*) FROM tasks t WHERE t.project_id = p.id AND t.status = 'done') AS done_tasks,
                       (SELECT count(*) FROM stats s WHERE s.project_id = p.id AND s.archived = 0) AS active_stats
                FROM projects p {where}
                ORDER BY p.archived_at IS NOT NULL, p.name COLLATE NOCASE
            """).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["completed"] = bool(
                item["archived_at"] is None
                and item["total_tasks"] > 0
                and item["done_tasks"] == item["total_tasks"]
            )
            result.append(item)
        return result

    def create_project(self, name, subtitle="", project_id=None):
        name = field(name, "Nombre del proyecto", 70)
        subtitle = field(subtitle, "Subtítulo", 90, required=False)
        pid = project_id.strip() if project_id else slugify(name, "proyecto")
        if len(pid) > 60 or not re.fullmatch(SLUG, pid):
            raise TrackerError("invalid_project", "Usa una clave como mi-app o tienda-web.")
        try:
            with self.transaction() as db:
                db.execute(
                    "INSERT INTO projects (id, name, subtitle, created_at) VALUES (?, ?, ?, ?)",
                    (pid, name, subtitle, now()),
                )
        except sqlite3.IntegrityError as error:
            raise TrackerError("project_exists", f"Ya existe un proyecto con la clave '{pid}'.") from error
        return {"id": pid, "name": name, "subtitle": subtitle}

    def archive_project(self, project_id, archived=True):
        with self.transaction() as db:
            self._require_project(db, project_id)
            db.execute(
                "UPDATE projects SET archived_at = ? WHERE id = ?",
                (now() if archived else None, project_id),
            )
        return {"id": project_id, "archived": bool(archived)}

    def delete_project(self, project_id):
        with self.transaction() as db:
            self._require_project(db, project_id)
            db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return {"id": project_id, "deleted": True}

    def save_subproject(self, project_id, subproject_id, name, *, color=None):
        name = field(name, "Nombre del subproyecto", 45)
        sid = subproject_id.strip() if subproject_id else slugify(name, "frente")
        if len(sid) > 45 or not re.fullmatch(SLUG, sid):
            raise TrackerError("invalid_subproject", "Usa una clave simple como play-store o app-movil.")
        with self.transaction() as db:
            self._require_project(db, project_id)
            existing = db.execute(
                "SELECT * FROM subprojects WHERE project_id = ? AND id = ?", (project_id, sid)
            ).fetchone()
            if existing:
                chosen = color or existing["color"]
                db.execute(
                    "UPDATE subprojects SET name = ?, color = ?, archived = 0 WHERE project_id = ? AND id = ?",
                    (name, chosen, project_id, sid),
                )
                return {"id": sid, "project": project_id, "name": name, "outcome": "updated"}
            count = db.execute("SELECT count(*) FROM subprojects WHERE project_id = ?", (project_id,)).fetchone()[0]
            chosen = color or STAT_PALETTE[count % len(STAT_PALETTE)]
            db.execute(
                "INSERT INTO subprojects (id, project_id, name, color, archived, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (sid, project_id, name, chosen, now()),
            )
            return {"id": sid, "project": project_id, "name": name, "outcome": "created"}

    def archive_subproject(self, project_id, subproject_id, archived=True):
        with self.transaction() as db:
            self._require_project(db, project_id)
            res = db.execute(
                "UPDATE subprojects SET archived = ? WHERE project_id = ? AND id = ?",
                (1 if archived else 0, project_id, subproject_id),
            )
            if res.rowcount != 1:
                raise TrackerError("unknown_subproject", f"Subproyecto '{subproject_id}' no encontrado.")
        return {"id": subproject_id, "project": project_id, "archived": bool(archived)}

    @staticmethod
    def _pick_free_slot(existing_positions):
        # Clean non-overlapping 3x4 grid of percentage slots on the corkboard
        candidates = [
            (4.0, 6.0), (36.0, 6.0), (68.0, 6.0),
            (6.0, 36.0), (38.0, 36.0), (69.0, 36.0),
            (4.0, 66.0), (36.0, 66.0), (68.0, 66.0),
            (20.0, 20.0), (52.0, 20.0), (20.0, 52.0), (52.0, 52.0),
        ]
        for cx, cy in candidates:
            if all(abs(cx - ex) > 14 or abs(cy - ey) > 16 for ex, ey in existing_positions):
                return cx, cy
        idx = len(existing_positions)
        return round(8 + (idx * 17) % 62, 1), round(10 + (idx * 19) % 64, 1)

    @staticmethod
    def _clean_checklist(items):
        if items is None:
            return []
        result = []
        for item in items[:20]:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    result.append({"text": text[:160], "done": False})
            elif isinstance(item, dict):
                text = str(item.get("text", "")).strip()
                if text:
                    result.append({"text": text[:160], "done": bool(item.get("done", False))})
        return result

    def save_task(
        self,
        project_id,
        title,
        *,
        status="todo",
        kind="quest",
        summary="",
        xp=25,
        stat_ids=None,
        depends_on=None,
        checklist=None,
        color=None,
        pos_x=None,
        pos_y=None,
        rot=None,
        subproject_id=None,
        task_id=None,
    ):
        title = field(title, "Título", 110)
        summary = field(summary, "Resumen", 600, required=False, multiline=True)
        if status not in STATUSES:
            raise TrackerError("invalid_status", f"Estado inválido. Usa uno de: {', '.join(STATUSES)}.")
        if kind not in KINDS:
            raise TrackerError("invalid_kind", f"Tipo inválido. Usa uno de: {', '.join(KINDS)}.")
        try:
            xp_val = int(xp)
        except (TypeError, ValueError) as error:
            raise TrackerError("invalid_xp", "XP debe ser un número entero entre 1 y 500.") from error
        if not 1 <= xp_val <= 500:
            raise TrackerError("invalid_xp", "XP debe estar entre 1 y 500.")
        chosen_color = color if color in COLORS else DEFAULT_KIND_COLOR[kind]
        clean_stats = list(dict.fromkeys(str(s).strip() for s in (stat_ids or []) if str(s).strip()))[:6]
        clean_deps = list(dict.fromkeys(str(d).strip() for d in (depends_on or []) if str(d).strip()))[:8]
        clean_check = self._clean_checklist(checklist)
        clean_sub = (subproject_id or "").strip() or None

        with self.transaction() as db:
            self._require_project(db, project_id)
            if clean_sub:
                sub_row = db.execute(
                    "SELECT id FROM subprojects WHERE project_id = ? AND id = ?", (project_id, clean_sub)
                ).fetchone()
                if sub_row is None:
                    raise TrackerError("unknown_subproject", f"Subproyecto '{clean_sub}' no existe en este proyecto.")
            if clean_stats:
                valid_stats = {
                    row["id"]
                    for row in db.execute(
                        "SELECT id FROM stats WHERE project_id = ?", (project_id,)
                    ).fetchall()
                }
                missing = [s for s in clean_stats if s not in valid_stats]
                if missing:
                    raise TrackerError(
                        "unknown_stat",
                        f"Stat(s) no definidos en este proyecto: {', '.join(missing)}. Créalos primero con save_stat.",
                    )
            if status != "done":
                db.execute("UPDATE projects SET archived_at = NULL WHERE id = ? AND archived_at IS NOT NULL", (project_id,))
            ts = now()
            if task_id:
                existing = db.execute(
                    "SELECT * FROM tasks WHERE id = ? AND project_id = ?", (task_id, project_id)
                ).fetchone()
                if existing is None:
                    raise TrackerError("not_found", f"Tarea '{task_id}' no encontrada.")
                clean_deps = [d for d in clean_deps if d != task_id]
                completed_at = existing["completed_at"]
                if status == "done" and not completed_at:
                    completed_at = ts
                elif status != "done":
                    completed_at = None
                db.execute(
                    """
                    UPDATE tasks
                    SET title = ?, summary = ?, status = ?, kind = ?, xp = ?,
                        subproject_id = ?, stat_ids = ?, depends_on = ?, checklist = ?, color = ?,
                        pos_x = COALESCE(?, pos_x), pos_y = COALESCE(?, pos_y),
                        rot = COALESCE(?, rot), updated_at = ?, completed_at = ?
                    WHERE id = ? AND project_id = ?
                    """,
                    (
                        title, summary, status, kind, xp_val,
                        clean_sub, compact_json(clean_stats), compact_json(clean_deps), compact_json(clean_check),
                        chosen_color, pos_x, pos_y, rot, ts, completed_at, task_id, project_id,
                    ),
                )
                return {"id": task_id, "project": project_id, "status": status, "outcome": "updated"}

            active_pos = [
                (row["pos_x"], row["pos_y"])
                for row in db.execute(
                    "SELECT pos_x, pos_y FROM tasks WHERE project_id = ? AND status != 'done' AND pos_x IS NOT NULL",
                    (project_id,),
                ).fetchall()
            ]
            slot_x, slot_y = self._pick_free_slot(active_pos)
            new_id = f"T-{secrets.token_hex(3).upper()}"
            default_x = pos_x if pos_x is not None else slot_x
            default_y = pos_y if pos_y is not None else slot_y
            default_rot = rot if rot is not None else round(((len(active_pos) % 5) - 2) * 0.7, 2)
            completed_at = ts if status == "done" else None
            db.execute(
                """
                INSERT INTO tasks (
                    id, project_id, subproject_id, title, summary, status, kind, xp,
                    stat_ids, depends_on, checklist, pos_x, pos_y, rot, color,
                    created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id, project_id, clean_sub, title, summary, status, kind, xp_val,
                    compact_json(clean_stats), compact_json(clean_deps), compact_json(clean_check),
                    default_x, default_y, default_rot, chosen_color, ts, ts, completed_at,
                ),
            )
            return {"id": new_id, "project": project_id, "status": status, "outcome": "created"}

    def save_tasks(self, project_id, items):
        if not isinstance(items, list) or not 1 <= len(items) <= 30:
            raise TrackerError("invalid_batch", "Envía una lista de entre 1 y 30 tareas.")
        saved = []
        for raw in items:
            if not isinstance(raw, dict):
                raise TrackerError("invalid_batch", "Cada elemento de tasks debe ser un objeto.")
            saved.append(self.save_task(
                project_id,
                raw.get("title", ""),
                status=raw.get("status", "todo"),
                kind=raw.get("kind", "quest"),
                summary=raw.get("summary", ""),
                xp=raw.get("xp", 25),
                stat_ids=raw.get("stat_ids"),
                depends_on=raw.get("depends_on"),
                checklist=raw.get("checklist"),
                color=raw.get("color"),
                subproject_id=raw.get("subproject") or raw.get("subproject_id"),
                task_id=raw.get("task_id") or raw.get("id"),
            ))
        return {"project": project_id, "count": len(saved), "saved": saved}

    def move_task(
        self, project_id, task_id, status=None, *,
        checklist=None, pos_x=None, pos_y=None, stat_ids=None, subproject_id=...
    ):
        with self.transaction() as db:
            self._require_project(db, project_id)
            row = db.execute(
                "SELECT * FROM tasks WHERE id = ? AND project_id = ?", (task_id, project_id)
            ).fetchone()
            if row is None:
                raise TrackerError("not_found", f"Tarea '{task_id}' no encontrada.")
            next_status = status if status is not None else row["status"]
            if next_status not in STATUSES:
                raise TrackerError("invalid_status", f"Estado inválido: {next_status}.")
            if next_status != "done":
                db.execute("UPDATE projects SET archived_at = NULL WHERE id = ? AND archived_at IS NOT NULL", (project_id,))
            ts = now()
            completed_at = row["completed_at"]
            if next_status == "done" and not completed_at:
                completed_at = ts
            elif next_status != "done":
                completed_at = None
            next_check = compact_json(self._clean_checklist(checklist)) if checklist is not None else row["checklist"]
            if stat_ids is not None:
                clean_stats = list(dict.fromkeys(str(s).strip() for s in stat_ids if str(s).strip()))[:6]
                next_stats = compact_json(clean_stats)
            else:
                next_stats = row["stat_ids"]
            if subproject_id is ...:
                next_sub = row["subproject_id"]
            else:
                next_sub = (subproject_id or "").strip() or None
                if next_sub:
                    sub_row = db.execute(
                        "SELECT id FROM subprojects WHERE project_id = ? AND id = ?", (project_id, next_sub)
                    ).fetchone()
                    if sub_row is None:
                        raise TrackerError("unknown_subproject", f"Subproyecto '{next_sub}' no existe.")
            db.execute(
                """
                UPDATE tasks
                SET status = ?, checklist = ?, stat_ids = ?, subproject_id = ?,
                    pos_x = COALESCE(?, pos_x), pos_y = COALESCE(?, pos_y),
                    updated_at = ?, completed_at = ?
                WHERE id = ? AND project_id = ?
                """,
                (next_status, next_check, next_stats, next_sub, pos_x, pos_y, ts, completed_at, task_id, project_id),
            )
        return {"id": task_id, "project": project_id, "status": next_status, "outcome": "moved"}

    def delete_task(self, project_id, task_id):
        with self.transaction() as db:
            self._require_project(db, project_id)
            res = db.execute("DELETE FROM tasks WHERE id = ? AND project_id = ?", (task_id, project_id))
            if res.rowcount != 1:
                raise TrackerError("not_found", f"Tarea '{task_id}' no encontrada.")
            # Remove dangling dependency references
            rows = db.execute("SELECT id, depends_on FROM tasks WHERE project_id = ?", (project_id,)).fetchall()
            for row in rows:
                deps = json.loads(row["depends_on"])
                if task_id in deps:
                    deps = [d for d in deps if d != task_id]
                    db.execute("UPDATE tasks SET depends_on = ? WHERE id = ?", (compact_json(deps), row["id"]))
        return {"id": task_id, "deleted": True}

    @staticmethod
    def _clean_maturity(value):
        if value is None or value == "":
            return None
        try:
            num = int(value)
        except (TypeError, ValueError) as error:
            raise TrackerError("invalid_maturity", "maturity debe ser un entero entre 0 y 99.") from error
        if not 0 <= num <= 99:
            raise TrackerError("invalid_maturity", "maturity debe estar entre 0 y 99.")
        return num

    @staticmethod
    def _maturity_band(score):
        if score <= 25:
            return "Inicial"
        if score <= 50:
            return "Funcional"
        if score <= 75:
            return "Sólido"
        return "Pulido"

    @staticmethod
    def _clean_tier(value):
        if value is None or value == "":
            return None
        try:
            num = int(value)
        except (TypeError, ValueError) as error:
            raise TrackerError("invalid_tier", "tier debe ser un entero entre 1 y 10.") from error
        if not 1 <= num <= 10:
            raise TrackerError("invalid_tier", "tier debe estar entre 1 y 10.")
        return num

    def save_stat(
        self, project_id, stat_id, name, *,
        description="", color=None, target_xp=100, maturity=..., tier=..., tier_label=..., role=...
    ):
        name = field(name, "Nombre del stat", 40)
        description = field(description, "Descripción", 200, required=False)
        sid = stat_id.strip() if stat_id else slugify(name, "stat")
        if len(sid) > 40 or not re.fullmatch(SLUG, sid):
            raise TrackerError("invalid_stat", "Usa una clave simple como diseno o marketing-ventas.")
        try:
            target = max(25, min(2000, int(target_xp)))
        except (TypeError, ValueError) as error:
            raise TrackerError("invalid_target_xp", "target_xp debe ser un entero entre 25 y 2000.") from error
        clean_mat = ... if maturity is ... else self._clean_maturity(maturity)
        clean_tier = ... if tier is ... else self._clean_tier(tier)
        clean_tlabel = ... if tier_label is ... else field(tier_label, "Etapa del nivel", 40, required=False)
        if role is not ... and role is not None and role not in STAT_ROLES:
            raise TrackerError("invalid_role", f"role debe ser uno de: {', '.join(STAT_ROLES)}.")
        with self.transaction() as db:
            self._require_project(db, project_id)
            existing = db.execute(
                "SELECT * FROM stats WHERE project_id = ? AND id = ?", (project_id, sid)
            ).fetchone()
            if existing:
                chosen_color = color or existing["color"]
                next_mat = existing["maturity"] if clean_mat is ... else clean_mat
                next_tier = existing["tier"] if (clean_tier is ... or clean_tier is None) else clean_tier
                next_tlabel = existing["tier_label"] if clean_tlabel is ... else clean_tlabel
                next_role = existing["role"] if (role is ... or role is None) else role
                db.execute(
                    """
                    UPDATE stats
                    SET name = ?, description = ?, color = ?, target_xp = ?,
                        maturity = ?, tier = ?, tier_label = ?, role = ?, archived = 0
                    WHERE project_id = ? AND id = ?
                    """,
                    (name, description, chosen_color, target, next_mat, next_tier, next_tlabel, next_role, project_id, sid),
                )
                return {
                    "id": sid, "project": project_id, "name": name, "role": next_role,
                    "tier": next_tier, "tier_label": next_tlabel, "maturity": next_mat, "outcome": "updated",
                }
            count = db.execute("SELECT count(*) FROM stats WHERE project_id = ?", (project_id,)).fetchone()[0]
            chosen_color = color or STAT_PALETTE[count % len(STAT_PALETTE)]
            init_mat = None if clean_mat is ... else clean_mat
            init_tier = 1 if (clean_tier is ... or clean_tier is None) else clean_tier
            init_tlabel = "" if clean_tlabel is ... else clean_tlabel
            init_role = "base" if (role is ... or role is None) else role
            db.execute(
                """
                INSERT INTO stats (id, project_id, name, description, color, target_xp, maturity, tier, tier_label, role, archived, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (sid, project_id, name, description, chosen_color, target, init_mat, init_tier, init_tlabel, init_role, now()),
            )
            return {
                "id": sid, "project": project_id, "name": name, "role": init_role,
                "tier": init_tier, "tier_label": init_tlabel, "maturity": init_mat, "outcome": "created",
            }

    def archive_stat(self, project_id, stat_id, archived=True):
        with self.transaction() as db:
            self._require_project(db, project_id)
            res = db.execute(
                "UPDATE stats SET archived = ? WHERE project_id = ? AND id = ?",
                (1 if archived else 0, project_id, stat_id),
            )
            if res.rowcount != 1:
                raise TrackerError("unknown_stat", f"Stat '{stat_id}' no encontrado.")
        return {"id": stat_id, "project": project_id, "archived": bool(archived)}

    def save_medal(self, project_id, medal_id, title, *, criteria="", stat_id=None, unlocked=False):
        title = field(title, "Título de la medalla", 80)
        criteria = field(criteria, "Criterio", 220, required=False)
        mid = medal_id.strip() if medal_id else slugify(title, "medalla")
        if len(mid) > 50 or not re.fullmatch(SLUG, mid):
            raise TrackerError("invalid_medal", "Usa una clave simple para la medalla.")
        with self.transaction() as db:
            self._require_project(db, project_id)
            if stat_id:
                row = db.execute(
                    "SELECT id FROM stats WHERE project_id = ? AND id = ?", (project_id, stat_id)
                ).fetchone()
                if row is None:
                    raise TrackerError("unknown_stat", f"Stat '{stat_id}' no existe en este proyecto.")
            existing = db.execute(
                "SELECT * FROM medals WHERE project_id = ? AND id = ?", (project_id, mid)
            ).fetchone()
            ts = now()
            if existing:
                unlocked_at = existing["unlocked_at"]
                if unlocked and not unlocked_at:
                    unlocked_at = ts
                elif not unlocked:
                    unlocked_at = None
                db.execute(
                    """
                    UPDATE medals SET title = ?, criteria = ?, stat_id = ?, unlocked_at = ?
                    WHERE project_id = ? AND id = ?
                    """,
                    (title, criteria, stat_id, unlocked_at, project_id, mid),
                )
                return {"id": mid, "project": project_id, "unlocked": bool(unlocked_at), "outcome": "updated"}
            unlocked_at = ts if unlocked else None
            db.execute(
                """
                INSERT INTO medals (id, project_id, title, criteria, stat_id, unlocked_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, project_id, title, criteria, stat_id, unlocked_at, ts),
            )
            return {"id": mid, "project": project_id, "unlocked": bool(unlocked_at), "outcome": "created"}

    def delete_medal(self, project_id, medal_id):
        with self.transaction() as db:
            self._require_project(db, project_id)
            res = db.execute("DELETE FROM medals WHERE project_id = ? AND id = ?", (project_id, medal_id))
            if res.rowcount != 1:
                raise TrackerError("not_found", f"Medalla '{medal_id}' no encontrada.")
        return {"id": medal_id, "deleted": True}

    def get_board(self, project_id, subproject=None):
        sub_filter = (subproject or "").strip() or None
        with self.transaction() as db:
            proj = dict(self._require_project(db, project_id))
            sub_rows = db.execute(
                "SELECT * FROM subprojects WHERE project_id = ? AND archived = 0 ORDER BY created_at ASC",
                (project_id,),
            ).fetchall()
            all_task_rows = db.execute(
                """
                SELECT * FROM tasks WHERE project_id = ?
                ORDER BY CASE status WHEN 'doing' THEN 0 WHEN 'blocked' THEN 1 WHEN 'todo' THEN 2 ELSE 3 END,
                         COALESCE(completed_at, updated_at) DESC
                """,
                (project_id,),
            ).fetchall()
            stat_rows = db.execute(
                "SELECT * FROM stats WHERE project_id = ? ORDER BY archived ASC, created_at ASC",
                (project_id,),
            ).fetchall()
            medal_rows = db.execute(
                "SELECT * FROM medals WHERE project_id = ? ORDER BY unlocked_at IS NULL, created_at ASC",
                (project_id,),
            ).fetchall()

        all_tasks = []
        for row in all_task_rows:
            item = dict(row)
            item["stat_ids"] = json.loads(item["stat_ids"])
            item["depends_on"] = json.loads(item["depends_on"])
            item["checklist"] = json.loads(item["checklist"])
            all_tasks.append(item)

        subprojects = []
        for row in sub_rows:
            sp = dict(row)
            sp["archived"] = bool(sp["archived"])
            sp_tasks = [t for t in all_tasks if t["subproject_id"] == sp["id"]]
            sp["total_tasks"] = len(sp_tasks)
            sp["done_tasks"] = sum(1 for t in sp_tasks if t["status"] == "done")
            sp["active_tasks"] = len(sp_tasks) - sp["done_tasks"]
            subprojects.append(sp)

        tasks = [t for t in all_tasks if t["subproject_id"] == sub_filter] if sub_filter else all_tasks
        counts = {"todo": 0, "doing": 0, "blocked": 0, "done": 0}
        total_xp = 0
        uncategorized = 0
        for item in tasks:
            counts[item["status"]] += 1
            if item["status"] == "done":
                total_xp += item["xp"]
            if not item["stat_ids"]:
                uncategorized += 1

        stats = []
        active_stats = []
        for row in stat_rows:
            st = dict(row)
            st["archived"] = bool(st["archived"])
            done_xp = sum(t["xp"] for t in tasks if t["status"] == "done" and st["id"] in t["stat_ids"])
            pending_xp = sum(t["xp"] for t in tasks if t["status"] != "done" and st["id"] in t["stat_ids"])
            done_cnt = sum(1 for t in tasks if t["status"] == "done" and st["id"] in t["stat_ids"])
            total_cnt = sum(1 for t in tasks if st["id"] in t["stat_ids"])
            st["xp"] = done_xp
            st["pending_xp"] = pending_xp
            st["tier"] = int(st.get("tier") or 1)
            st["tier_label"] = st.get("tier_label") or ""
            st["role"] = st.get("role") or "base"
            st["level"] = st["tier"]
            total_area_xp = done_xp + pending_xp
            auto_score = min(99, round(done_xp * 99 / total_area_xp)) if total_area_xp > 0 else 0
            score = st["maturity"] if st["maturity"] is not None else auto_score
            st["score"] = score
            st["score_source"] = "manual" if st["maturity"] is not None else "auto"
            st["band"] = self._maturity_band(score)
            st["progress_pct"] = min(100, round(score * 100 / 99))
            st["done_count"] = done_cnt
            st["total_count"] = total_cnt
            stats.append(st)
            if not st["archived"] and st["role"] != "passive":
                active_stats.append(st)

        medals = []
        for row in medal_rows:
            m = dict(row)
            m["unlocked"] = bool(m["unlocked_at"])
            medals.append(m)

        weakest = None
        if len(active_stats) >= 2:
            weakest_row = min(active_stats, key=lambda s: (s["score"], s["xp"]))
            strongest_row = max(active_stats, key=lambda s: (s["score"], s["xp"]))
            if strongest_row["score"] > weakest_row["score"]:
                weakest = {"id": weakest_row["id"], "name": weakest_row["name"], "score": weakest_row["score"], "band": weakest_row["band"]}

        hint = None
        if len(active_stats) == 0 and len(tasks) >= 2:
            hint = (
                f"Este proyecto ya tiene {len(tasks)} tareas sin ejes/stats definidos. "
                "Observa los temas recurrentes del trabajo y propón al usuario crear 2-4 stats "
                "emergentes (y una medalla significativa) si tiene sentido para sus objetivos."
            )
        elif len(active_stats) > 0 and uncategorized >= 3:
            hint = (
                f"Hay {uncategorized} tareas sin eje asignado. Si notas que surgió un frente nuevo "
                "del trabajo, propón al usuario crear un stat emergente o etiquetar esas tareas."
            )

        radar_mode = "none" if len(active_stats) == 0 else ("bars" if len(active_stats) < 3 else "polygon")
        total_tasks = len(tasks)
        summary = {
            "total_tasks": total_tasks,
            **counts,
            "total_xp": total_xp,
            "project_level": 1 + total_xp // 100,
            "completion_pct": round(counts["done"] * 100 / total_tasks) if total_tasks else 0,
            "active_stats": len(active_stats),
            "unlocked_medals": sum(1 for m in medals if m["unlocked"]),
            "total_medals": len(medals),
            "radar_mode": radar_mode,
            "weakest_stat": weakest,
            "stat_inference_hint": hint,
        }
        return {
            "project": proj,
            "active_subproject": sub_filter,
            "subprojects": subprojects,
            "summary": summary,
            "stats": stats,
            "medals": medals,
            "tasks": tasks,
        }

    @staticmethod
    def _clean_linked_stats(items):
        if not items:
            return []
        seen = set()
        result = []
        for item in items[:20]:
            if isinstance(item, str) and ":" in item:
                pid, sid = item.split(":", 1)
            elif isinstance(item, dict):
                pid = str(item.get("project_id") or item.get("project") or "").strip()
                sid = str(item.get("stat_id") or item.get("stat") or "").strip()
            else:
                continue
            pid, sid = pid.strip(), sid.strip()
            if pid and sid and (pid, sid) not in seen:
                seen.add((pid, sid))
                result.append({"project_id": pid, "stat_id": sid})
        return result

    @staticmethod
    def _clean_evidence(items):
        if not items:
            return []
        result = []
        for item in items[:20]:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    result.append({"text": text[:200], "xp": 25})
            elif isinstance(item, dict):
                text = str(item.get("text", "")).strip()
                if text:
                    try:
                        xp_val = max(0, min(500, int(item.get("xp", 25))))
                    except (TypeError, ValueError):
                        xp_val = 25
                    result.append({"text": text[:200], "xp": xp_val})
        return result

    def save_global_stat(
        self, stat_id, name, *,
        description="", color=None, target_xp=250, maturity=..., tier=..., tier_label=...,
        linked_stats=None, evidence=None
    ):
        name = field(name, "Nombre del stat global", 45)
        description = field(description, "Descripción", 240, required=False)
        sid = stat_id.strip() if stat_id else slugify(name, "perfil")
        if len(sid) > 45 or not re.fullmatch(SLUG, sid):
            raise TrackerError("invalid_stat", "Usa una clave simple como vendedor o arquitecto.")
        try:
            target = max(50, min(5000, int(target_xp)))
        except (TypeError, ValueError) as error:
            raise TrackerError("invalid_target_xp", "target_xp debe ser un entero entre 50 y 5000.") from error
        clean_mat = ... if maturity is ... else self._clean_maturity(maturity)
        clean_tier = ... if tier is ... else self._clean_tier(tier)
        clean_tlabel = ... if tier_label is ... else field(tier_label, "Etapa del nivel", 40, required=False)
        clean_links = self._clean_linked_stats(linked_stats)
        clean_ev = self._clean_evidence(evidence)
        with self.transaction() as db:
            existing = db.execute("SELECT * FROM global_stats WHERE id = ?", (sid,)).fetchone()
            if existing:
                chosen_color = color or existing["color"]
                next_mat = existing["maturity"] if clean_mat is ... else clean_mat
                next_tier = existing["tier"] if (clean_tier is ... or clean_tier is None) else clean_tier
                next_tlabel = existing["tier_label"] if clean_tlabel is ... else clean_tlabel
                next_links = compact_json(clean_links) if linked_stats is not None else existing["linked_stats"]
                next_ev = compact_json(clean_ev) if evidence is not None else existing["evidence"]
                db.execute(
                    """
                    UPDATE global_stats
                    SET name = ?, description = ?, color = ?, target_xp = ?, maturity = ?,
                        tier = ?, tier_label = ?, linked_stats = ?, evidence = ?, archived = 0
                    WHERE id = ?
                    """,
                    (name, description, chosen_color, target, next_mat, next_tier, next_tlabel, next_links, next_ev, sid),
                )
                return {
                    "id": sid, "name": name, "tier": next_tier,
                    "tier_label": next_tlabel, "maturity": next_mat, "outcome": "updated",
                }
            count = db.execute("SELECT count(*) FROM global_stats").fetchone()[0]
            chosen_color = color or STAT_PALETTE[count % len(STAT_PALETTE)]
            init_mat = None if clean_mat is ... else clean_mat
            init_tier = 1 if (clean_tier is ... or clean_tier is None) else clean_tier
            init_tlabel = "" if clean_tlabel is ... else clean_tlabel
            db.execute(
                """
                INSERT INTO global_stats (id, name, description, color, target_xp, maturity, tier, tier_label, linked_stats, evidence, archived, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (sid, name, description, chosen_color, target, init_mat, init_tier, init_tlabel, compact_json(clean_links), compact_json(clean_ev), now()),
            )
            return {
                "id": sid, "name": name, "tier": init_tier,
                "tier_label": init_tlabel, "maturity": init_mat, "outcome": "created",
            }

    def archive_global_stat(self, stat_id, archived=True):
        with self.transaction() as db:
            res = db.execute(
                "UPDATE global_stats SET archived = ? WHERE id = ?",
                (1 if archived else 0, stat_id),
            )
            if res.rowcount != 1:
                raise TrackerError("unknown_stat", f"Stat global '{stat_id}' no encontrado.")
        return {"id": stat_id, "archived": bool(archived)}

    def get_global_profile(self):
        projects = self.list_projects(include_archived=False)
        with self.transaction() as db:
            all_tasks = [dict(r) for r in db.execute("SELECT * FROM tasks").fetchall()]
            all_pstats = [dict(r) for r in db.execute("SELECT * FROM stats WHERE archived = 0 ORDER BY project_id, created_at").fetchall()]
            all_gstats = [dict(r) for r in db.execute("SELECT * FROM global_stats ORDER BY archived ASC, created_at ASC").fetchall()]
            all_medals = [dict(r) for r in db.execute("SELECT * FROM medals").fetchall()]

        proj_names = {p["id"]: p["name"] for p in projects}
        done_tasks = []
        total_xp = 0
        for t in all_tasks:
            t["stat_ids"] = json.loads(t["stat_ids"])
            if t["status"] == "done":
                done_tasks.append(t)
                total_xp += t["xp"]

        # Compute XP per (project_id, stat_id)
        pstat_map = {}
        project_stats = []
        for ps in all_pstats:
            if ps["project_id"] not in proj_names:
                continue
            xp = sum(t["xp"] for t in done_tasks if t["project_id"] == ps["project_id"] and ps["id"] in t["stat_ids"])
            cnt = sum(1 for t in done_tasks if t["project_id"] == ps["project_id"] and ps["id"] in t["stat_ids"])
            entry = {
                "project_id": ps["project_id"],
                "project_name": proj_names[ps["project_id"]],
                "stat_id": ps["id"],
                "name": ps["name"],
                "color": ps["color"],
                "xp": xp,
                "done_count": cnt,
            }
            pstat_map[(ps["project_id"], ps["id"])] = entry
            project_stats.append(entry)

        global_stats = []
        active_gstats = []
        linked_keys = set()
        for row in all_gstats:
            gs = dict(row)
            gs["archived"] = bool(gs["archived"])
            gs["linked_stats"] = json.loads(gs["linked_stats"])
            gs["evidence"] = json.loads(gs["evidence"])
            linked_xp = 0
            linked_details = []
            for lk in gs["linked_stats"]:
                key = (lk["project_id"], lk["stat_id"])
                if key in pstat_map:
                    linked_keys.add(key)
                    linked_xp += pstat_map[key]["xp"]
                    linked_details.append(pstat_map[key])
            ev_xp = sum(e.get("xp", 0) for e in gs["evidence"])
            gs["xp"] = linked_xp + ev_xp
            gs["tier"] = int(gs.get("tier") or 1)
            gs["tier_label"] = gs.get("tier_label") or ""
            gs["level"] = gs["tier"]
            auto_score = min(99, round(gs["xp"] * 99 / max(gs["target_xp"], 1)))
            score = gs["maturity"] if gs["maturity"] is not None else auto_score
            gs["score"] = score
            gs["score_source"] = "manual" if gs["maturity"] is not None else "auto"
            gs["band"] = self._maturity_band(score)
            gs["progress_pct"] = min(100, round(score * 100 / 99))
            gs["linked_details"] = linked_details
            global_stats.append(gs)
            if not gs["archived"]:
                active_gstats.append(gs)

        projects_with_done = {t["project_id"] for t in done_tasks if t["project_id"] in proj_names}
        unlinked_pstats = [ps for k, ps in pstat_map.items() if k not in linked_keys and ps["xp"] > 0]
        hint = None
        if len(active_gstats) == 0 and (len(projects_with_done) >= 2 or len(done_tasks) >= 4):
            hint = (
                f"Ya acumulas {len(done_tasks)} logros completados en {len(projects_with_done)} "
                f"{'proyecto' if len(projects_with_done) == 1 else 'proyectos'}. Analiza los patrones "
                "que se repiten (por ejemplo ventas, diseño, arquitectura, liderazgo técnico) y propón "
                "al usuario 2-3 stats globales de autodescubrimiento."
            )
        elif len(active_gstats) > 0 and len(unlinked_pstats) >= 2:
            hint = (
                f"Hay {len(unlinked_pstats)} stats de proyectos con avance aún sin vincular al perfil global. "
                "Evalúa si refuerzan un stat global existente o revelan una faceta nueva del desarrollador."
            )

        radar_mode = "none" if len(active_gstats) == 0 else ("bars" if len(active_gstats) < 3 else "polygon")
        recent_done = sorted(
            [t for t in done_tasks if t["project_id"] in proj_names],
            key=lambda x: x.get("completed_at") or x.get("updated_at") or "",
            reverse=True,
        )[:12]
        return {
            "summary": {
                "total_projects": len(projects),
                "active_projects": sum(1 for p in projects if not p["completed"]),
                "completed_projects": sum(1 for p in projects if p["completed"]),
                "done_tasks": len(done_tasks),
                "total_xp": total_xp,
                "global_level": 1 + total_xp // 200,
                "unlocked_medals": sum(1 for m in all_medals if m["unlocked_at"]),
                "active_global_stats": len(active_gstats),
                "radar_mode": radar_mode,
                "global_inference_hint": hint,
            },
            "global_stats": global_stats,
            "project_stats": project_stats,
            "recent_achievements": [
                {
                    "id": t["id"],
                    "project_id": t["project_id"],
                    "project_name": proj_names[t["project_id"]],
                    "title": t["title"],
                    "xp": t["xp"],
                    "completed_at": t["completed_at"] or t["updated_at"],
                }
                for t in recent_done
            ],
        }
