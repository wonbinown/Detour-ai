"""F1 사이트별 프로젝트 — docs/platform/ACCEPTANCE_CRITERIA.md F1-1~F1-12.
원본 기록(JSON)은 읽기만 하고, DB는 지워도 같은 ID·연결로 다시 만들어지는지를 본다."""

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src import diagnosis, platform_db, web_app
from tests.test_diagnosis_flow import write_run
from tests.test_motion import completed_diagnosis


def tree_hash(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for sub in ("diagnoses", "path_runs", "judgements") for p in (root / "data" / sub).rglob("*") if p.is_file()}


def legacy_run(root: Path, pid: str, url: str, model: str | None = None):
    """진단 없이 실행된 예전 과제 기록(다른 사이트)."""
    write_run(root, pid, verdict="SUCCESS", clicks=1)
    p = root / "data" / "path_runs" / pid / "path_result.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data["start_url"] = url
    if model:
        data["model"] = model
    p.write_text(json.dumps(data), encoding="utf-8")


class PlatformDbTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="f1_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.diag = completed_diagnosis(self.root, {"T-001": ("PA", "FAILURE", 1, None), "T-002": ("PB", "SUCCESS", 2, None)})
        legacy_run(self.root, "PL", "https://Other.example:8443/start")
        legacy_run(self.root, "PM", "https://mock.example/", model="fake-deterministic")

    def test_migrations_apply_once_and_seed_local_owner(self):  # F1-1, F1-2
        conn = platform_db.connect(self.root)
        self.addCleanup(conn.close)
        self.assertEqual(platform_db.schema_version(conn), len(platform_db.MIGRATIONS))  # D-034: 2번(계정) 추가
        self.assertEqual(platform_db.migrate(conn), [])  # 다시 실행해도 아무것도 적용하지 않는다
        role = conn.execute("SELECT role FROM memberships WHERE workspace_id='ws_local' AND user_id='user_local'").fetchone()[0]
        self.assertEqual(role, "owner")

    def test_origin_rules(self):
        self.assertEqual(platform_db.origin_of("https://WWW.Example.com/a?b=1"), "https://www.example.com")
        self.assertEqual(platform_db.origin_of("http://example.com:80/"), "http://example.com")
        self.assertEqual(platform_db.origin_of("https://example.com:8443/x"), "https://example.com:8443")
        self.assertIsNone(platform_db.origin_of("ftp://example.com/"))
        self.assertIsNone(platform_db.origin_of("not a url"))
        pid = platform_db.project_id_for("https://www.example.com")
        self.assertRegex(pid, r"^www-example-com-[0-9a-f]{6}$")
        self.assertNotEqual(pid, platform_db.project_id_for("http://www.example.com"))

    def test_existing_records_link_to_site_projects(self):  # F1-3
        projects = {p["origin"]: p for p in platform_db.list_projects(self.root)}
        self.assertEqual(set(projects), {"https://s.example", "https://other.example:8443", "https://mock.example"})
        s = platform_db.get_project(self.root, projects["https://s.example"]["id"])
        self.assertEqual([d["diagnosis_id"] for d in s["diagnoses"]], [self.diag["diagnosis_id"]])
        conn = platform_db.connect(self.root)
        self.addCleanup(conn.close)
        links = {r["path_run_id"]: (r["diagnosis_id"], r["task_id"]) for r in conn.execute("SELECT * FROM run_index")}
        self.assertEqual(links["PA"], (self.diag["diagnosis_id"], "T-001"))
        self.assertEqual(links["PB"], (self.diag["diagnosis_id"], "T-002"))
        self.assertEqual(links["PL"], (None, None))  # 진단 밖 기록도 사이트 프로젝트에 들어간다
        self.assertEqual(projects["https://other.example:8443"]["diagnoses"], 0)

    def test_rebuild_gives_same_ids_and_links(self):  # F1-4
        before = platform_db.list_projects(self.root)
        platform_db.db_path(self.root).unlink()
        for extra in self.root.glob("data/detour.db-*"):
            extra.unlink()
        after = platform_db.list_projects(self.root)
        key = lambda rows: sorted((p["id"], p["origin"], p["diagnoses"], p["runs"]) for p in rows)  # noqa: E731
        self.assertEqual(key(before), key(after))

    def test_sync_never_writes_source_records(self):  # F1-5
        before = tree_hash(self.root)
        platform_db.list_projects(self.root)
        platform_db.get_project(self.root, platform_db.project_id_for("https://s.example"))
        self.assertEqual(tree_hash(self.root), before)

    def test_only_changed_records_are_reindexed(self):  # F1-6
        platform_db.sync(self.root)
        self.assertEqual(platform_db.sync(self.root)["runs"], 0)
        j = self.root / "data" / "judgements" / "PA" / "judgement.json"
        later = time.time() + 5
        os.utime(j, (later, later))
        self.assertEqual(platform_db.sync(self.root)["runs"], 1)

    def test_diagnosis_counts_match_the_report(self):  # F1-7
        s = platform_db.get_project(self.root, platform_db.project_id_for("https://s.example"))
        d = s["diagnoses"][0]
        rep = diagnosis.build_report(self.root, diagnosis.DiagnosisStore(self.root).load(self.diag["diagnosis_id"]))
        c = rep["counts"]
        self.assertEqual(d["judged"], c["reached"] + c["not_reached"] + c["blocked"] + c["no_navigation"])
        self.assertEqual(d["reached"], c["reached"])
        self.assertEqual((d["judged"], d["reached"]), (2, 1))

    def test_mock_runs_are_marked(self):  # F1-8
        projects = {p["origin"]: p for p in platform_db.list_projects(self.root)}
        self.assertTrue(projects["https://mock.example"]["mock_only"])
        self.assertFalse(projects["https://s.example"]["mock_only"])


class ProjectPagesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="f1p_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.client = web_app.app.test_client()

    def test_empty_state_and_404(self):  # F1-9
        body = self.client.get("/projects").data.decode("utf-8")
        self.assertIn('data-testid="project-empty"', body)
        self.assertEqual(self.client.get("/projects/no-such-abc123").status_code, 404)
        self.assertEqual(self.client.get("/projects/..%2Fetc").status_code, 404)

    def test_pages_link_together(self):  # F1-10, F1-11
        d = completed_diagnosis(self.root, {"T-001": ("PA", "SUCCESS", 1, None)})
        pid = platform_db.project_id_for("https://s.example")
        listing = self.client.get("/projects").data.decode("utf-8")
        self.assertIn(f'href="/projects/{pid}"', listing)
        self.assertIn('href="/projects" aria-current="page"', listing)
        page = self.client.get(f"/projects/{pid}").data.decode("utf-8")
        self.assertIn('action="/diagnoses"', page)
        self.assertIn('name="url" value="https://s.example/"', page)  # 마지막으로 진단한 주소
        self.assertIn('href="/runs?site=s.example"', page)
        self.assertIn(f'href="/d/{d["diagnosis_id"]}"', page)
        diag_page = self.client.get(f"/d/{d['diagnosis_id']}").data.decode("utf-8")
        self.assertIn(f'href="/projects/{pid}"', diag_page)
        runs = self.client.get("/runs?site=s.example").data.decode("utf-8")
        self.assertIn("조건에 맞는 기록 <b>1</b>건 · 전체 1건", runs)


class ProjectBrowserTest(unittest.TestCase):  # F1-12
    def test_layout_and_keyboard(self):
        from playwright.sync_api import sync_playwright
        from werkzeug.serving import make_server

        root = Path(tempfile.mkdtemp(prefix="f1b_"))
        self.addCleanup(shutil.rmtree, root, True)
        completed_diagnosis(root, {"T-001": ("PA", "SUCCESS", 1, None), "T-002": ("PB", "FAILURE", 2, None)})
        with patch("src.web_app.PROJECT_ROOT", root), patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "openai"}):
            server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_port}"
            with sync_playwright() as p:
                b = p.chromium.launch()
                for width in (1440, 390):
                    page = b.new_page(viewport={"width": width, "height": 900}, reduced_motion="reduce")
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(base + "/projects")
                    page.keyboard.press("Tab")  # 건너뛰기 링크
                    page.locator(".project-row").first.focus()
                    page.keyboard.press("Enter")
                    page.wait_for_url("**/projects/*")
                    self.assertEqual(page.inner_text("[data-testid=project-name]"), "s.example")
                    self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
                    self.assertEqual(page.locator("[data-testid=diagnosis-history] tbody tr").count(), 1)
                    self.assertEqual(errors, [])
                    page.close()
                b.close()


if __name__ == "__main__":
    unittest.main()
