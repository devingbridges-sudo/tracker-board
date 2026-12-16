"""Local web-in-window desktop workspace for Tracker Board."""

import argparse
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from tracker import TrackerError, TrackerStore, default_data_dir


APP_DIR = Path(__file__).resolve().parent
UI_HTML = APP_DIR / "ui" / "index.html"


def python_cli_executable():
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        sibling = exe.with_name("python.exe")
        if sibling.exists():
            return str(sibling)
    return str(exe)


def build_mcp_config(data_dir):
    return {
        "mcpServers": {
            "tracker-board": {
                "command": python_cli_executable(),
                "args": [
                    str((APP_DIR / "server.py").resolve()),
                    "--data-dir",
                    str(Path(data_dir).resolve()),
                ],
            }
        }
    }


def find_app_browser():
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


class DesktopServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, store: TrackerStore, token=None):
        self.store = store
        self.token = token or secrets.token_urlsafe(32)
        self.last_activity = time.monotonic()
        self.had_client = False
        super().__init__(address, DesktopHandler)


class DesktopHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def send_json(self, payload, status=HTTPStatus.OK):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def send_bytes(self, data, content_type, status=HTTPStatus.OK):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > 2_000_000:
            raise TrackerError("payload_too_large", "La solicitud supera el tamaño máximo.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise TrackerError("invalid_json", "JSON inválido.") from error
        if not isinstance(data, dict):
            raise TrackerError("invalid_json", "Se esperaba un objeto JSON.")
        return data

    def require_token(self):
        provided = self.headers.get("X-Session-Token", "")
        if not secrets.compare_digest(provided, self.server.token):
            self.send_json({"error": "Sesión local no autorizada."}, HTTPStatus.FORBIDDEN)
            return False
        return True

    def do_GET(self):
        self.server.last_activity = time.monotonic()
        self.server.had_client = True
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            html = UI_HTML.read_text(encoding="utf-8").replace("{{SESSION_TOKEN}}", self.server.token)
            self.send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if not parsed.path.startswith("/api/"):
            self.send_json({"error": "No encontrado."}, HTTPStatus.NOT_FOUND)
            return
        if not self.require_token():
            return
        try:
            self._handle_get(parsed)
        except (TrackerError, sqlite3.Error, OSError) as error:
            status = HTTPStatus.BAD_REQUEST if isinstance(error, TrackerError) else HTTPStatus.INTERNAL_SERVER_ERROR
            self.send_json({"error": str(error)}, status)

    def do_POST(self):
        self.server.last_activity = time.monotonic()
        self.server.had_client = True
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_json({"error": "No encontrado."}, HTTPStatus.NOT_FOUND)
            return
        if not self.require_token():
            return
        try:
            body = self.read_json()
            self._handle_post(parsed.path, body)
        except (TrackerError, sqlite3.Error, OSError) as error:
            status = HTTPStatus.BAD_REQUEST if isinstance(error, TrackerError) else HTTPStatus.INTERNAL_SERVER_ERROR
            self.send_json({"error": str(error)}, status)

    def do_DELETE(self):
        self.server.last_activity = time.monotonic()
        self.server.had_client = True
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_json({"error": "No encontrado."}, HTTPStatus.NOT_FOUND)
            return
        if not self.require_token():
            return
        try:
            self._handle_delete(parsed.path)
        except (TrackerError, sqlite3.Error, OSError) as error:
            status = HTTPStatus.BAD_REQUEST if isinstance(error, TrackerError) else HTTPStatus.INTERNAL_SERVER_ERROR
            self.send_json({"error": str(error)}, status)

    def _handle_get(self, parsed):
        path = parsed.path
        store = self.server.store
        if path == "/api/meta":
            self.send_json({
                "data_dir": str(store.root),
                "mcp_config": build_mcp_config(store.root),
            })
            return
        if path == "/api/global-profile":
            self.send_json(store.get_global_profile())
            return
        if path == "/api/projects":
            qs = parse_qs(parsed.query)
            include_archived = qs.get("archived", ["0"])[0] in ("1", "true")
            self.send_json({"projects": store.list_projects(include_archived=include_archived)})
            return
        parts = [unquote(part) for part in path.strip("/").split("/")]
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "board":
            qs = parse_qs(parsed.query)
            sub = qs.get("subproject", [None])[0]
            self.send_json(store.get_board(parts[2], subproject=sub))
            return
        self.send_json({"error": "Ruta no encontrada."}, HTTPStatus.NOT_FOUND)

    def _handle_post(self, path, body):
        store = self.server.store
        if path == "/api/projects":
            created = store.create_project(
                body.get("name", ""),
                subtitle=body.get("subtitle", ""),
                project_id=body.get("id") or None,
            )
            self.send_json(created, HTTPStatus.CREATED)
            return
        if path == "/api/global-stats":
            gkwargs = {
                "description": body.get("description", ""),
                "color": body.get("color") or None,
                "target_xp": body.get("target_xp", 250),
                "linked_stats": body.get("linked_stats"),
                "evidence": body.get("evidence"),
            }
            if "maturity" in body:
                gkwargs["maturity"] = body.get("maturity")
            if "tier" in body:
                gkwargs["tier"] = body.get("tier")
            if "tier_label" in body:
                gkwargs["tier_label"] = body.get("tier_label")
            saved = store.save_global_stat(body.get("id", ""), body.get("name", ""), **gkwargs)
            self.send_json(saved, HTTPStatus.CREATED if saved["outcome"] == "created" else HTTPStatus.OK)
            return
        parts = [unquote(part) for part in path.strip("/").split("/")]
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "global-stats" and parts[3] == "archive":
            self.send_json(store.archive_global_stat(parts[2], archived=bool(body.get("archived", True))))
            return
        if len(parts) >= 4 and parts[0] == "api" and parts[1] == "projects":
            pid = parts[2]
            resource = parts[3]
            if resource == "archive" and len(parts) == 4:
                self.send_json(store.archive_project(pid, archived=bool(body.get("archived", True))))
                return
            if resource == "subprojects" and len(parts) == 4:
                saved = store.save_subproject(
                    pid,
                    body.get("id", ""),
                    body.get("name", ""),
                    color=body.get("color") or None,
                )
                self.send_json(saved, HTTPStatus.CREATED if saved["outcome"] == "created" else HTTPStatus.OK)
                return
            if resource == "subprojects" and len(parts) == 6 and parts[5] == "archive":
                self.send_json(store.archive_subproject(pid, parts[4], archived=bool(body.get("archived", True))))
                return
            if resource == "tasks" and len(parts) == 4:
                saved = store.save_task(
                    pid,
                    body.get("title", ""),
                    status=body.get("status", "todo"),
                    kind=body.get("kind", "quest"),
                    summary=body.get("summary", ""),
                    xp=body.get("xp", 25),
                    stat_ids=body.get("stat_ids"),
                    depends_on=body.get("depends_on"),
                    checklist=body.get("checklist"),
                    color=body.get("color"),
                    pos_x=body.get("pos_x"),
                    pos_y=body.get("pos_y"),
                    rot=body.get("rot"),
                    subproject_id=body.get("subproject_id") or None,
                    task_id=body.get("id") or None,
                )
                self.send_json(saved, HTTPStatus.CREATED if saved["outcome"] == "created" else HTTPStatus.OK)
                return
            if resource == "tasks" and len(parts) == 6 and parts[5] == "move":
                move_kwargs = {
                    "status": body.get("status"),
                    "checklist": body.get("checklist"),
                    "pos_x": body.get("pos_x"),
                    "pos_y": body.get("pos_y"),
                    "stat_ids": body.get("stat_ids"),
                }
                if "subproject_id" in body:
                    move_kwargs["subproject_id"] = body.get("subproject_id")
                moved = store.move_task(pid, parts[4], **move_kwargs)
                self.send_json(moved)
                return
            if resource == "stats" and len(parts) == 4:
                skwargs = {
                    "description": body.get("description", ""),
                    "color": body.get("color") or None,
                    "target_xp": body.get("target_xp", 100),
                }
                if "maturity" in body:
                    skwargs["maturity"] = body.get("maturity")
                if "tier" in body:
                    skwargs["tier"] = body.get("tier")
                if "tier_label" in body:
                    skwargs["tier_label"] = body.get("tier_label")
                if "role" in body:
                    skwargs["role"] = body.get("role")
                saved = store.save_stat(pid, body.get("id", ""), body.get("name", ""), **skwargs)
                self.send_json(saved, HTTPStatus.CREATED if saved["outcome"] == "created" else HTTPStatus.OK)
                return
            if resource == "stats" and len(parts) == 6 and parts[5] == "archive":
                self.send_json(store.archive_stat(pid, parts[4], archived=bool(body.get("archived", True))))
                return
            if resource == "medals" and len(parts) == 4:
                saved = store.save_medal(
                    pid,
                    body.get("id", ""),
                    body.get("title", ""),
                    criteria=body.get("criteria", ""),
                    stat_id=body.get("stat_id") or None,
                    unlocked=bool(body.get("unlocked", False)),
                )
                self.send_json(saved, HTTPStatus.CREATED if saved["outcome"] == "created" else HTTPStatus.OK)
                return

        self.send_json({"error": "Operación no encontrada."}, HTTPStatus.NOT_FOUND)

    def _handle_delete(self, path):
        store = self.server.store
        parts = [unquote(part) for part in path.strip("/").split("/")]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "projects":
            self.send_json(store.delete_project(parts[2]))
            return
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "projects":
            pid, resource, item_id = parts[2], parts[3], parts[4]
            if resource == "tasks":
                self.send_json(store.delete_task(pid, item_id))
                return
            if resource == "medals":
                self.send_json(store.delete_medal(pid, item_id))
                return
        self.send_json({"error": "Recurso no encontrado."}, HTTPStatus.NOT_FOUND)


def launch_window(url, data_dir):
    browser = find_app_browser()
    if browser:
        profile = Path(data_dir).resolve() / ".ui-profile"
        profile.mkdir(parents=True, exist_ok=True)
        return subprocess.Popen([
            str(browser),
            f"--app={url}",
            "--window-size=1280,820",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
        ])
    webbrowser.open(url)
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=default_data_dir(APP_DIR))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    store = TrackerStore(args.data_dir)
    server = DesktopServer(("127.0.0.1", args.port), store)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"

    if args.no_browser:
        print(f"Tracker Board escuchando en {url}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    started = time.monotonic()
    proc = launch_window(url, store.root)
    try:
        if proc is not None:
            proc.wait()
            # If Edge/Chrome handed off to an existing process and exited immediately,
            # keep the local server alive while the UI tab is actively polling.
            if time.monotonic() - started < 5.0:
                while True:
                    time.sleep(1.0)
                    idle = time.monotonic() - server.last_activity
                    if not server.had_client and time.monotonic() - started > 20.0:
                        break
                    if server.had_client and idle > 12.0:
                        break
        else:
            thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
