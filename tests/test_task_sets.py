"""F3 과제 세트와 개선 전후 비교 — 저장·수정(새 버전)·복제·재실행, 같은 조건 비교.
LLM은 부르지 않는다: 단위·경로 테스트는 저장된 기록 형식의 fixture, 브라우저 흐름은 가짜 LLM(DETOUR_LLM_PROVIDER=fake)과 로컬 fixture 사이트."""

import functools
import http.server
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src import comparison, diagnosis, reviews, task_sets, web_app
from tests.test_diagnosis_flow import ScriptedEngine, write_run
from tests.test_diagnosis_e2e import FIXTURES, SlowFixtureHandler

CRIT = [{"criterion_id": "SC-1", "criterion": "요금표가 보인다"}]


def make_diag(root: Path, store, tasks: list) -> dict:
    d = store.create("https://s.example/")
    store.update(d["diagnosis_id"], lambda x: x.update(status="completed", tasks=tasks))
    return store.load(d["diagnosis_id"])


class TaskSetStoreTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="f3_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = diagnosis.DiagnosisStore(self.root)
        self.diag = make_diag(self.root, self.store, [
            {"task_id": "T-001", "goal": "요금을 비교한다", "enabled": True, "status": "done"},
            {"task_id": "T-002", "goal": "환불 규정을 바꿔 적었다", "enabled": True, "status": "done"},
            {"task_id": "T-003", "goal": "꺼 둔 과제", "enabled": False, "status": "off"}])
        self.specs = [{"task_id": "T-001", "goal": "요금을 비교한다", "success_criteria": CRIT},
                      {"task_id": "T-002", "goal": "환불 규정을 확인한다", "success_criteria": CRIT}]

    def test_create_copies_goals_and_only_matching_criteria(self):
        ts = task_sets.create_from_diagnosis(self.root, self.diag, self.specs)
        items = task_sets.latest(ts)["items"]
        self.assertEqual([i["goal"] for i in items], ["요금을 비교한다", "환불 규정을 바꿔 적었다"])  # 꺼 둔 과제 제외
        self.assertEqual(items[0]["success_criteria"], CRIT)
        self.assertIsNone(items[1]["success_criteria"])  # 문장이 기준과 다르면 기준을 옮기지 않는다
        self.assertEqual(ts["project_id"], "s-example-" + ts["project_id"].split("-")[-1])
        self.assertEqual(task_sets.load(self.root, ts["set_id"])["versions"][0]["conditions"], {"viewport": "desktop", "max_steps": 8})

    def test_edit_makes_a_new_version_and_keeps_the_old_one(self):
        ts = task_sets.create_from_diagnosis(self.root, self.diag, self.specs)
        v1 = json.loads(json.dumps(task_sets.latest(ts)))
        ts = task_sets.add_version(self.root, ts["set_id"], ["요금을 비교한다", "새 과제를 한다"],
                                   {"viewport": "mobile", "max_steps": "99"}, note="휴대폰으로")
        self.assertEqual([v["version"] for v in ts["versions"]], [1, 2])
        self.assertEqual(ts["versions"][0], v1)  # 이전 버전은 그대로
        v2 = ts["versions"][1]
        self.assertEqual(v2["conditions"], {"viewport": "mobile", "max_steps": 8})  # 범위 밖 값은 잘라 낸다
        self.assertEqual(v2["items"][0]["item_id"], v1["items"][0]["item_id"])     # 그대로 둔 과제는 같은 항목·기준
        self.assertEqual(v2["items"][0]["success_criteria"], CRIT)
        self.assertNotIn(v2["items"][1]["item_id"], {i["item_id"] for i in v1["items"]})
        self.assertIsNone(v2["items"][1]["success_criteria"])
        with self.assertRaises(task_sets.TaskSetError):
            task_sets.add_version(self.root, ts["set_id"], ["요금을 비교한다", "새 과제를 한다"], {"viewport": "mobile", "max_steps": 8})

    def test_duplicate_leaves_the_original_alone(self):
        ts = task_sets.create_from_diagnosis(self.root, self.diag, self.specs)
        before = task_sets.load(self.root, ts["set_id"])
        copy = task_sets.duplicate(self.root, ts["set_id"])
        self.assertNotEqual(copy["set_id"], ts["set_id"])
        self.assertEqual(copy["copied_from"], {"set_id": ts["set_id"], "version": 1})
        self.assertEqual(task_sets.latest(copy)["items"], task_sets.latest(ts)["items"])
        self.assertEqual(task_sets.load(self.root, ts["set_id"]), before)

    def test_rerun_uses_the_set_without_discovery(self):
        ts = task_sets.create_from_diagnosis(self.root, self.diag, self.specs)
        engine = ScriptedEngine(self.root)
        engine.observe = lambda diag, set_stage: diag.update(observation_run_id="RUN2", start_url=diag["url"])
        engine.prepare = lambda *a: self.fail("과제 세트 재진단은 과제 찾기를 하지 않는다")
        worker = diagnosis.Worker(self.store, engine)
        worker.start()
        d = diagnosis.create_for_task_set(self.store, ts, 1, "메뉴 이름을 바꿈")
        worker.submit("prepare", d["diagnosis_id"])
        worker.join_idle(10)
        d = self.store.load(d["diagnosis_id"])
        self.assertEqual(d["status"], "ready")
        self.assertEqual(d["llm_calls"], 0)
        self.assertTrue(diagnosis.valid_task_id("S-001"))  # 세트 과제 결과 화면이 404가 되던 결함(2026-11-01)
        self.assertEqual([(t["task_id"], t["item_id"], t["source"]) for t in d["tasks"]],
                         [("S-001", "I-001", "task_set"), ("S-002", "I-002", "user")])
        self.assertEqual(self.store.load_spec(d["diagnosis_id"], "S-001")["success_criteria"], CRIT)
        self.assertIsNone(self.store.load_spec(d["diagnosis_id"], "S-002"))  # 기준 없는 과제는 시작할 때 검증
        self.assertEqual((d["task_set"]["version"], d["change_note"]), (1, "메뉴 이름을 바꿈"))

    def test_engine_passes_the_version_conditions_to_the_executor(self):
        captured = {}

        def fake_execute(*a, **k):
            captured.update(k)
            raise RuntimeError("stop after capture")

        engine = diagnosis.Engine(self.root)
        diag = {"url": "https://s.example/", "observation_run_id": "R", "conditions": {"viewport": "mobile", "max_steps": 5}}
        with patch("src.path_executor.execute_path", fake_execute), self.assertRaises(RuntimeError):
            engine.run_task(diag, {"task_id": "S-001", "goal": "g"}, {}, "P", None, lambda p: None)
        self.assertEqual((captured["viewport"], captured["max_steps"]), ({"width": 390, "height": 844}, 5))


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="f3c_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = diagnosis.DiagnosisStore(self.root)
        base = make_diag(self.root, self.store, [{"task_id": "T-001", "goal": "요금을 비교한다", "enabled": True, "status": "done"},
                                                 {"task_id": "T-002", "goal": "환불 규정을 확인한다", "enabled": True, "status": "done"}])
        self.ts = task_sets.create_from_diagnosis(self.root, base, [{"task_id": "T-001", "goal": "요금을 비교한다", "success_criteria": CRIT},
                                                                    {"task_id": "T-002", "goal": "환불 규정을 확인한다", "success_criteria": CRIT}])

    def run_set(self, verdicts: dict, version=1, clicks=1):
        d = diagnosis.create_for_task_set(self.store, task_sets.load(self.root, self.ts["set_id"]), version)

        def finish(x):
            x["status"] = "completed"
            for t in x["tasks"]:
                pid = f"P{x['diagnosis_id'][-6:]}{t['task_id'].replace('-', '')}"  # 실행 ID 형식(하이픈 없음)
                write_run(self.root, pid, verdict=verdicts[t["item_id"]], clicks=clicks)
                t.update(status="done", path_run_id=pid)

        self.store.update(d["diagnosis_id"], finish)
        return self.store.load(d["diagnosis_id"])

    def test_same_version_compares_item_by_item(self):
        a = self.run_set({"I-001": "FAILURE", "I-002": "SUCCESS"}, clicks=3)
        b = self.run_set({"I-001": "SUCCESS", "I-002": "SUCCESS"}, clicks=1)
        c = comparison.compare(self.root, task_sets.load(self.root, self.ts["set_id"]), a, b)
        self.assertEqual([r["change"] for r in c["rows"]], ["better", "shorter"])
        self.assertEqual(c["counts"]["better"], 1)
        reviews.add_review(self.root, c["rows"][0]["b"]["task"]["path_run_id"], "agree", reviewer="A")
        reviews.add_review(self.root, c["rows"][0]["a"]["task"]["path_run_id"], "agree", reviewer="A")
        c = comparison.compare(self.root, task_sets.load(self.root, self.ts["set_id"]), a, b)
        self.assertEqual(c["rows"][0]["human_change"], "better")  # 사람 결론으로도 나아짐

    def test_refuses_different_versions_and_plain_diagnoses(self):
        a = self.run_set({"I-001": "SUCCESS", "I-002": "SUCCESS"})
        task_sets.add_version(self.root, self.ts["set_id"], ["요금을 비교한다"], {"viewport": "desktop", "max_steps": 8})
        b = self.run_set({"I-001": "SUCCESS"}, version=2)
        with self.assertRaises(comparison.CompareError) as e:
            comparison.compare(self.root, task_sets.load(self.root, self.ts["set_id"]), a, b)
        self.assertIn("버전이 다릅니다", str(e.exception))
        plain = make_diag(self.root, self.store, [])
        with self.assertRaises(comparison.CompareError):
            comparison.check_comparable(a, plain)


class TaskSetRoutesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="f3r_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root), patch("src.diagnosis.Worker.submit", lambda *a: None),
                  patch("src.web_app._unsafe_url_reason", lambda url: None)):  # 테스트 주소는 DNS 조회를 하지 않는다
            p.start()
            self.addCleanup(p.stop)
        self.client = web_app.app.test_client()
        store = diagnosis.DiagnosisStore(self.root)
        self.diag = make_diag(self.root, store, [{"task_id": "T-001", "goal": "요금을 비교한다", "enabled": True, "status": "done"}])
        store.save_specs(self.diag["diagnosis_id"], {"task_specs": [{"task_id": "T-001", "goal": "요금을 비교한다", "success_criteria": CRIT}]})

    def test_report_to_set_to_rerun(self):
        report = self.client.get(f"/d/{self.diag['diagnosis_id']}").data.decode("utf-8")
        self.assertIn('data-testid="save-task-set"', report)
        r = self.client.post(f"/d/{self.diag['diagnosis_id']}/task-set")
        self.assertEqual(r.status_code, 303)
        set_url = r.headers["Location"].split("?")[0]
        page = self.client.get(set_url).data.decode("utf-8")
        self.assertIn("요금을 비교한다", page)
        self.assertIn("성공 기준 1개", page)
        set_id = set_url.rsplit("/", 1)[1]
        r = self.client.post(f"/task-sets/{set_id}/run", data={"version": "1", "change_note": "메뉴 이름 바꿈"})
        self.assertEqual(r.status_code, 303)
        new_diag = diagnosis.DiagnosisStore(self.root).load(r.headers["Location"].rsplit("/", 1)[1])
        self.assertEqual((new_diag["task_set"]["set_id"], new_diag["status"]), (set_id, "preparing"))
        self.assertEqual(self.client.post(f"/task-sets/{set_id}/run", data={"version": "9"}).status_code, 400)
        r = self.client.post(f"/task-sets/{set_id}/versions", data={"goal": ["요금을 비교한다"], "viewport": "desktop", "max_steps": "8"})
        self.assertIn("error=", r.headers["Location"])  # 바뀐 것이 없으면 새 버전을 만들지 않고 이유를 보여 준다
        r = self.client.post(f"/task-sets/{set_id}/duplicate")
        self.assertIn("/task-sets/TS", r.headers["Location"])
        self.assertEqual(self.client.get("/task-sets/TS99990101T000000_abcdef").status_code, 404)
        self.assertEqual(self.client.get("/task-sets/..%2Fx").status_code, 404)
        project = self.client.get(f"/projects/{new_diag and __import__('src.platform_db', fromlist=['x']).project_id_for('https://s.example')}").data.decode("utf-8")
        self.assertIn('data-testid="project-task-sets"', project)


class TaskSetFlowBrowserTest(unittest.TestCase):
    """사용자 흐름 전체: 진단 → 세트로 저장 → 바꾼 점을 적고 다시 진단 → 시작 → 리포트 → 이전 진단과 비교 → 과제 결과·검수."""

    def test_full_loop(self):
        from playwright.sync_api import sync_playwright
        from werkzeug.serving import make_server

        tmp = Path(tempfile.mkdtemp(prefix="f3b_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(SlowFixtureHandler, directory=str(FIXTURES)))
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.shutdown)
        site_url = f"http://127.0.0.1:{site.server_address[1]}/index.html"
        with patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}), patch("src.web_app.PROJECT_ROOT", tmp):
            server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_port}"
            with sync_playwright() as p:
                b = p.chromium.launch()
                page = b.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/")
                page.fill("#url", site_url)
                page.click("#new button[type=submit]")
                page.wait_for_selector("#task-review", timeout=90000)
                page.click("#task-review button[type=submit]")
                page.click("#run-confirm [data-confirm]")  # D-033 실행 전 확인
                page.wait_for_selector("[data-testid=report]", timeout=180000)
                page.click("[data-testid=save-task-set] button")
                page.wait_for_selector("[data-testid=task-set-items]")
                goals = page.eval_on_selector_all(".set-goal", "els => els.map(e => e.innerText)")
                self.assertEqual(len(goals), 2)
                for note in ("메뉴 이름을 바꾼 뒤", "다시 한 번"):
                    page.fill("#change-note", note)
                    page.click("[data-testid=task-set-run] button[type=submit]")
                    page.wait_for_selector("#task-review", timeout=90000)
                    self.assertEqual(page.eval_on_selector_all(".task-goal[name^=goal_]", "els => els.map(e => e.value)"), goals)
                    page.click("#task-review button[type=submit]")
                    page.click("#run-confirm [data-confirm]")  # D-033 실행 전 확인
                    page.wait_for_selector("[data-testid=report-task-set]", timeout=180000)
                    if note == "메뉴 이름을 바꾼 뒤":
                        page.click("[data-testid=report-task-set] a")  # 세트 화면으로
                self.assertIn("다시 한 번", page.inner_text("[data-testid=report-task-set]"))
                page.click("[data-testid=compare-prev]")
                page.wait_for_selector("[data-testid=compare-table]")
                self.assertEqual(page.locator("[data-testid=compare-table] tbody tr").count(), 2)
                self.assertIn("다시 한 번", page.inner_text("[data-testid=compare-head]"))
                self.assertIn("단정할 수 없습니다", page.inner_text("main"))
                page.click("[data-testid=compare-table] tbody tr >> nth=0 >> td >> nth=2 >> a")
                page.wait_for_selector("[data-testid=review-panel]")
                self.assertIn("/t/S-001", page.url)
                self.assertEqual(errors, [])
                b.close()


if __name__ == "__main__":
    unittest.main()
