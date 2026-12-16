import asyncio
import json
import sqlite3
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from desktop import DesktopServer
from tracker import TrackerError, TrackerStore


class TrackerStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = TrackerStore(self.tmp.name)

    def test_project_starts_clean_and_emergent_stats_evolve_radar_modes(self):
        proj = self.store.create_project("App Móvil", subtitle="Demo móvil")
        pid = proj["id"]
        board = self.store.get_board(pid)
        self.assertEqual(board["summary"]["radar_mode"], "none")
        self.assertIsNone(board["summary"]["stat_inference_hint"])

        # Add 2 tasks without stats -> triggers emergent stat hint
        t1 = self.store.save_task(pid, "Definir paleta burdeos", status="done", xp=25)
        t2 = self.store.save_task(pid, "Publicar catálogo de prueba", status="doing", xp=50, depends_on=[t1["id"]])
        board = self.store.get_board(pid)
        self.assertIsNotNone(board["summary"]["stat_inference_hint"])
        self.assertEqual(board["summary"]["total_xp"], 25)

        # 1-2 stats -> bars mode; 3+ stats -> polygon mode + weakest stat
        self.store.save_stat(pid, "diseno", "Diseño", target_xp=100)
        self.store.save_stat(pid, "ingenieria", "Ingeniería", target_xp=100)
        self.assertEqual(self.store.get_board(pid)["summary"]["radar_mode"], "bars")
        self.store.save_stat(pid, "ventas", "Marketing y Ventas", target_xp=100)

        self.store.move_task(pid, t1["id"], stat_ids=["diseno"])
        self.store.move_task(pid, t2["id"], status="done", stat_ids=["ventas"])
        board = self.store.get_board(pid)
        self.assertEqual(board["summary"]["radar_mode"], "polygon")
        self.assertEqual(board["summary"]["weakest_stat"]["id"], "ingenieria")
        self.assertEqual(board["summary"]["weakest_stat"]["score"], 0)
        self.store.save_stat(pid, "diseno", "Craft Visual", maturity=84)
        diseno_stat = [s for s in self.store.get_board(pid)["stats"] if s["id"] == "diseno"][0]
        self.assertEqual(diseno_stat["score"], 84)
        self.assertEqual(diseno_stat["band"], "Pulido")
        # Tier/scope upgrade: Nv.1 -> Nv.2 with recalibrated maturity and class role
        self.store.save_stat(pid, "ventas", "Exposición", tier=2, tier_label="Play Store", maturity=15, role="class")
        dist = [s for s in self.store.get_board(pid)["stats"] if s["id"] == "ventas"][0]
        self.assertEqual((dist["tier"], dist["tier_label"], dist["score"], dist["role"]), (2, "Play Store", 15, "class"))
        # Crystallizing a stat as passive removes it from the active polygon without deleting it
        self.store.save_stat(pid, "diseno", "Diseño", role="passive")
        self.assertEqual(self.store.get_board(pid)["summary"]["radar_mode"], "bars")

        # Archiving a stat keeps task history intact
        self.store.archive_stat(pid, "ingenieria", archived=True)
        self.assertEqual(self.store.get_board(pid)["summary"]["radar_mode"], "bars")

        # Medals
        self.store.save_medal(pid, "primer-catalogo", "Primer catálogo publicado", stat_id="ventas", unlocked=True)
        self.assertEqual(self.store.get_board(pid)["summary"]["unlocked_medals"], 1)

        # WAL mode verified
        db = sqlite3.connect(self.store.database)
        try:
            mode = db.execute("PRAGMA journal_mode").fetchone()[0].lower()
        finally:
            db.close()
        self.assertEqual(mode, "wal")

    def test_delete_task_cleans_dangling_dependencies(self):
        pid = self.store.create_project("Memento")["id"]
        t1 = self.store.save_task(pid, "Paso base")["id"]
        t2 = self.store.save_task(pid, "Paso siguiente", depends_on=[t1])["id"]
        self.store.delete_task(pid, t1)
        tasks = self.store.get_board(pid)["tasks"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["id"], t2)
        self.assertEqual(tasks[0]["depends_on"], [])

    def test_subprojects_filtering_and_non_overlapping_slots(self):
        pid = self.store.create_project("App Móvil")["id"]
        sp = self.store.save_subproject(pid, "play-store", "Lanzamiento Play Store")
        self.assertEqual(sp["outcome"], "created")
        t1 = self.store.save_task(pid, "Configurar Play Console", subproject_id="play-store")
        t2 = self.store.save_task(pid, "Probar Audio Web")
        t3 = self.store.save_task(pid, "Build AAB v2", subproject_id="play-store")

        full = self.store.get_board(pid)
        self.assertEqual(len(full["tasks"]), 3)
        self.assertEqual(full["subprojects"][0]["active_tasks"], 2)
        coords = [(t["pos_x"], t["pos_y"]) for t in full["tasks"]]
        self.assertEqual(len(set(coords)), 3)

        filtered = self.store.get_board(pid, subproject="play-store")
        self.assertEqual({t["id"] for t in filtered["tasks"]}, {t1["id"], t3["id"]})
        self.assertNotIn(t2["id"], {t["id"] for t in filtered["tasks"]})

        deleted = self.store.delete_project(pid)
        self.assertTrue(deleted["deleted"])
        self.assertEqual(self.store.list_projects(include_archived=True), [])

    def test_project_auto_completes_and_reopens_on_new_task(self):
        pid = self.store.create_project("Proyecto Demo")["id"]
        self.assertFalse(self.store.list_projects()[0]["completed"])
        t1 = self.store.save_task(pid, "Única tarea", status="doing")["id"]
        self.assertFalse(self.store.list_projects()[0]["completed"])
        self.store.move_task(pid, t1, status="done")
        self.assertTrue(self.store.list_projects()[0]["completed"])
        # Adding a new active task brings it back to active projects automatically
        self.store.save_task(pid, "Nueva mejora futura", status="todo")
        self.assertFalse(self.store.list_projects()[0]["completed"])

    def test_global_profile_rolls_up_cross_project_stats_and_evidence(self):
        p1 = self.store.create_project("Tienda Web")["id"]
        p2 = self.store.create_project("App Móvil")["id"]
        self.store.save_stat(p1, "ventas", "Ventas")
        self.store.save_stat(p2, "lanzamiento", "Lanzamiento")
        self.store.save_task(p1, "Publicar catálogo", status="done", xp=40, stat_ids=["ventas"])
        self.store.save_task(p2, "Ficha Play Store", status="done", xp=50, stat_ids=["lanzamiento"])

        profile = self.store.get_global_profile()
        self.assertEqual(profile["summary"]["radar_mode"], "none")
        self.assertIsNotNone(profile["summary"]["global_inference_hint"])

        self.store.save_global_stat(
            "vendedor",
            "Vendedor",
            description="Emerge del trabajo comercial y de lanzamiento entre proyectos.",
            linked_stats=[f"{p1}:ventas", f"{p2}:lanzamiento"],
            evidence=[{"text": "Cerró validación comercial en 2 productos", "xp": 30}],
        )
        updated = self.store.get_global_profile()
        self.assertEqual(updated["summary"]["radar_mode"], "bars")
        vendedor = updated["global_stats"][0]
        self.assertEqual(vendedor["xp"], 120)
        self.assertEqual(len(vendedor["linked_details"]), 2)


class MCPTrackerTest(unittest.TestCase):
    def test_direct_access_mcp_workflow(self):
        with TemporaryDirectory() as root:
            asyncio.run(self._run_mcp(root))

    async def _run_mcp(self, root):
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).with_name("server.py").resolve()), "--data-dir", root],
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            init = await session.initialize()
            self.assertIn("emerg", init.instructions.lower())

            async def call(tool_name, **kwargs):
                res = await session.call_tool(tool_name, kwargs)
                self.assertFalse(res.isError, res)
                return json.loads(res.content[0].text)

            proj = await call("create_project", name="Tienda Web", subtitle="Catálogo")
            await call("save_subproject", project=proj["id"], id="catalogo", name="Catálogo")
            batch = await call(
                "save_tasks",
                project=proj["id"],
                tasks=[
                    {"title": "Validar catálogo PDF", "status": "doing", "xp": 30, "subproject": "catalogo"},
                    {"title": "Medir conversión WhatsApp", "status": "todo", "xp": 20},
                ],
            )
            self.assertEqual(batch["count"], 2)
            t1 = batch["saved"][0]
            board = await call("get_board", project=proj["id"])
            self.assertIn("ejes/stats", board["summary"]["stat_inference_hint"])
            sub_board = await call("get_board", project=proj["id"], subproject="catalogo")
            self.assertEqual(len(sub_board["tasks"]), 1)

            await call("save_stat", project=proj["id"], id="ventas", name="Ventas")
            await call("move_task", project=proj["id"], task_id=t1["id"], status="done", stat_ids=["ventas"])
            await call("save_medal", project=proj["id"], id="lanzamiento", title="Lanzamiento", stat_id="ventas", unlocked=True)
            updated = await call("get_board", project=proj["id"])
            self.assertEqual(updated["summary"]["total_xp"], 30)
            self.assertEqual(updated["summary"]["unlocked_medals"], 1)
            # Token diet: done tasks omitted by default on MCP get_board
            self.assertEqual(updated["done_omitted"], 1)
            self.assertTrue(all(t["status"] != "done" for t in updated["tasks"]))
            self.assertNotIn("pos_x", updated["tasks"][0])
            full_mcp = await call("get_board", project=proj["id"], include_done=True)
            self.assertEqual(len(full_mcp["tasks"]), 2)

            await call(
                "save_global_stat",
                id="vendedor",
                name="Vendedor",
                linked_stats=[f"{proj['id']}:ventas"],
            )
            profile = await call("get_global_profile")
            self.assertEqual(profile["global_stats"][0]["xp"], 30)


class DesktopApiTest(unittest.TestCase):
    def test_token_guard_and_board_endpoints(self):
        with TemporaryDirectory() as root:
            store = TrackerStore(root)
            server = DesktopServer(("127.0.0.1", 0), store, token="test-secret")
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with self.assertRaises(HTTPError) as err:
                    urlopen(f"{base}/api/projects")
                self.assertEqual(err.exception.code, 403)

                def req(path, method="GET", body=None):
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    r = Request(f"{base}{path}", data=data, method=method, headers={
                        "X-Session-Token": "test-secret",
                        "Content-Type": "application/json",
                    })
                    with urlopen(r) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                proj = req("/api/projects", "POST", {"name": "Tracker Board"})
                task = req(f"/api/projects/{proj['id']}/tasks", "POST", {"title": "Primera tarjeta"})
                req(f"/api/projects/{proj['id']}/tasks/{task['id']}/move", "POST", {"pos_x": 42.5, "pos_y": 21.0})
                board = req(f"/api/projects/{proj['id']}/board")
                self.assertEqual(board["tasks"][0]["pos_x"], 42.5)
                deleted = req(f"/api/projects/{proj['id']}", "DELETE")
                self.assertTrue(deleted["deleted"])
                self.assertEqual(req("/api/projects")["projects"], [])
                req("/api/global-stats", "POST", {"name": "Arquitecto", "evidence": [{"text": "MCP local", "xp": 25}]})
                gp = req("/api/global-profile")
                self.assertEqual(gp["global_stats"][0]["xp"], 25)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
