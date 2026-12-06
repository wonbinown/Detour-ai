"""R1 독립 검토(2026-10-31, 5개 관점 + 반박 검증)에서 확인된 결함의 회귀 테스트."""

import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import diagnosis, diagnosis_view, llm_client, result_view, task_validator, web_app
from test_diagnosis_flow import ScriptedEngine, write_run

pytestmark = pytest.mark.unit


def new_store():
    root = Path(tempfile.mkdtemp())
    return root, diagnosis.DiagnosisStore(root)


def prepared(root, store, engine=None):
    engine = engine or ScriptedEngine(root)
    worker = diagnosis.Worker(store, engine)
    diag = store.create("https://s.example/")
    worker.submit("prepare", diag["diagnosis_id"])
    assert worker.join_idle(10)
    return worker, engine, store.load(diag["diagnosis_id"])


class BudgetScopeTest(unittest.TestCase):
    """프로세스 누적 상한(300회)에 묶여 오래 켠 서버에서 진단이 모두 실패하던 문제."""

    def test_scope_counts_separately_and_blocks_over_limit(self):
        before = llm_client._call_count
        with llm_client.call_budget(2) as st:
            self.assertEqual((llm_client._reserve_call(), llm_client._reserve_call()), (1, 2))
            with self.assertRaises(llm_client.LLMBudgetError):
                llm_client._reserve_call()
            self.assertEqual(llm_client.scoped_calls(), 2)
        self.assertEqual(llm_client._call_count, before)  # 범위 안 호출은 프로세스 누적에 넣지 않는다
        self.assertIsNone(llm_client.scoped_calls())

    def test_process_cap_does_not_block_a_diagnosis(self):
        with patch.object(llm_client, "_call_count", 10_000):
            with llm_client.call_budget(5):
                self.assertEqual(llm_client._reserve_call(), 1)

    def test_budget_hit_inside_task_is_skipped_not_error(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root)

        def boom(*a, **k):
            raise llm_client.LLMBudgetError("이 진단의 LLM 호출 상한(120회)에 도달해 더 수행하지 않았습니다.")

        engine.run_task = boom
        worker, _, diag = prepared(root, store, engine)
        store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"]}))
        worker.submit("run", diag["diagnosis_id"])
        worker.join_idle(10)
        t = store.load(diag["diagnosis_id"])["tasks"][0]
        self.assertEqual(t["status"], "skipped_budget")
        self.assertNotIn("DETOUR_", t["error"])


class ReviewSubmitTest(unittest.TestCase):
    """거절된 과제 검토 제출이 일부 저장되어 직접 추가 과제가 쌓이던 문제."""

    def test_rejected_submit_changes_nothing(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        _, _, diag = prepared(root, store)
        did = diag["diagnosis_id"]
        before = json.dumps(store.load(did)["tasks"], ensure_ascii=False)
        client = web_app.app.test_client()
        with patch("src.web_app.PROJECT_ROOT", root), patch.object(diagnosis, "runtime", lambda r: (store, diagnosis.Worker(store, ScriptedEngine(root)))):
            for _ in range(3):
                resp = client.post(f"/d/{did}/start", data={"enabled": ["T-001", "T-002", "T-004"],
                                                            "new_goal": ["a1 과제", "a2 과제", "a3 과제"]})
                self.assertEqual(resp.status_code, 400)
                self.assertIn("최대", resp.data.decode("utf-8"))
        after = store.load(did)
        self.assertEqual(json.dumps(after["tasks"], ensure_ascii=False), before)
        self.assertEqual(after["status"], "ready")


class WorkerFailureTest(unittest.TestCase):
    def test_worker_exception_marks_tasks_and_reason(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root)
        worker, _, diag = prepared(root, store, engine)
        store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001", "T-002"]}))
        with patch.object(diagnosis.Worker, "_run_tasks", side_effect=RuntimeError("boom")):
            worker.submit("run", diag["diagnosis_id"])
            worker.join_idle(10)
        d = store.load(diag["diagnosis_id"])
        self.assertEqual(d["status"], "interrupted")
        self.assertEqual(d["interrupt_reason"], "worker_error")
        self.assertTrue(all(t["status"] in ("interrupted", "rejected", "off") for t in d["tasks"]))
        v = diagnosis_view.build(root, d, {"screenshot": lambda *a: "", "observation": lambda r: "",
                                           "task": lambda *a: "", "diagnosis": lambda x: ""})
        self.assertIn("예상하지 못한 오류", v["interrupt_text"])
        self.assertEqual(v["flow_step"], 3)

    def test_resume_requeues_running_and_keeps_specs(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root)
        worker, _, diag = prepared(root, store, engine)
        did = diag["diagnosis_id"]
        store.update(did, lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"], "new_goals": ["회사 연락처를 찾는다", "채용 공고를 확인한다"]}))
        worker.submit("run", did)
        worker.join_idle(10)
        self.assertEqual(engine.validated_user, ["회사 연락처를 찾는다", "채용 공고를 확인한다"])

        def stuck(d):  # 마지막 과제가 끝나지 못한 채 멈춘 상황
            d["status"] = "interrupted"
            d["tasks"][-1]["status"] = "running"

        store.update(did, stuck)
        store.update(did, diagnosis.resume)
        worker.submit("run", did)
        worker.join_idle(10)
        self.assertEqual(engine.validated_user, ["회사 연락처를 찾는다", "채용 공고를 확인한다"])  # 다시 검증하지 않음
        specs = json.loads((store.dir(did) / "task_specs.json").read_text(encoding="utf-8"))
        self.assertEqual({s["task_id"] for s in specs["task_specs"]}, {"U-001", "U-002"})
        self.assertEqual(store.load(did)["tasks"][-1]["status"], "done")

    def test_completed_with_errors_can_retry_with_new_allowance(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root, outcomes={"T-001": "raise"})
        worker, _, diag = prepared(root, store, engine)
        did = diag["diagnosis_id"]
        store.update(did, lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001", "T-002"]}))
        worker.submit("run", did)
        worker.join_idle(10)
        d = store.load(did)
        self.assertEqual(diagnosis.build_report(root, d)["retryable"], 1)
        engine.outcomes = {}
        store.update(did, diagnosis.resume)
        self.assertGreater(store.load(did)["max_calls"], d["llm_calls"])
        worker.submit("run", did)
        worker.join_idle(10)
        self.assertEqual([t["status"] for t in store.load(did)["tasks"][:2]], ["done", "done"])


class ReportTruthTest(unittest.TestCase):
    def setUp(self):
        self.root, self.store = new_store()
        self.addCleanup(shutil.rmtree, self.root, True)

    def run_with(self, outcomes, enabled):
        engine = ScriptedEngine(self.root, outcomes=outcomes, calls_per_task=10)
        worker, _, diag = prepared(self.root, self.store, engine)
        self.store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(d, {"enabled": enabled}))
        worker.submit("run", diag["diagnosis_id"])
        worker.join_idle(10)
        return self.store.load(diag["diagnosis_id"])

    def test_headline_counts_errors(self):
        d = self.run_with({"T-001": "SUCCESS", "T-002": "raise"}, ["T-001", "T-002"])
        r = diagnosis.build_report(self.root, d)
        self.assertEqual(r["headline"], "과제 2개 중 1개가 성공 기준을 충족했습니다")  # 오류 과제를 빼고 '1개 중 1개'로 보이지 않게
        self.assertEqual(r["counts"]["error"], 1)

    def test_no_judged_tasks_headline(self):
        d = self.run_with({"T-001": "raise"}, ["T-001"])
        self.assertEqual(diagnosis.build_report(self.root, d)["headline"], "과제 1개 중 판정까지 끝난 과제가 없습니다")

    def test_same_title_from_two_tasks_both_listed(self):
        d = self.run_with({"T-001": "FAILURE", "T-002": "FAILURE"}, ["T-001", "T-002"])
        top = diagnosis.build_report(self.root, d)["top_issues"]
        self.assertEqual({f["task_id"] for f in top if f["basis"] == "measured"}, {"T-001", "T-002"})

    def test_progress_tone_for_failed_task_is_not_green(self):
        d = self.run_with({"T-001": "FAILURE"}, ["T-001"])
        d["status"] = "running"  # 진행 화면 기준으로 그려 본다
        rows = diagnosis_view.task_rows(self.root, d, {"screenshot": lambda *a: "", "task": lambda *a: "/t"})
        self.assertEqual(rows[0]["tone"], "no")
        self.assertEqual(rows[0]["kind_text"], "도달하지 못함")


class ZeroClickRuleTest(unittest.TestCase):
    def test_zero_click_with_agent_failure_but_judge_success_is_no_navigation(self):
        pr = {"success": False, "steps": [{"step_no": 1, "url": "https://s/", "action": "finish_failure"}]}
        v = result_view.build_verdict({"judgement": {"verdict": "SUCCESS"}}, pr)
        self.assertFalse(v["navigation_required"])


class PagesTest(unittest.TestCase):
    def test_404_is_korean_and_review_text_updates(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        write_run(root, "20261031T000000Z_aaaaaa")
        client = web_app.app.test_client()
        with patch("src.web_app.PROJECT_ROOT", root):
            r = client.get("/d/D20990101T000000_abcdef")
            self.assertEqual(r.status_code, 404)
            self.assertIn("찾을 수 없", r.data.decode("utf-8"))
            self.assertNotIn("Not Found", r.data.decode("utf-8"))
            diagnosis.save_review(root, "20261031T000000Z_aaaaaa", "agree", "요금표가 보인다", "SUCCESS")
            body = client.get("/runs/20261031T000000Z_aaaaaa").data.decode("utf-8")
        self.assertIn("판정이 맞음: 요금표가 보인다", body)
        self.assertNotIn("아직 안 함", body)


class ValidatorRealPathTest(unittest.TestCase):
    """AC-6·AC-11을 실제 Validator 경로로(가짜 엔진 없이)."""

    EVIDENCE = {"page": {"url": "https://s.example/", "title": "Shop"},
                "elements": [{"element_id": "E-0001", "text": "요금", "href": "https://s.example/plans"}],
                "content_blocks": []}

    def test_met_on_start_prediction_turns_task_off(self):
        llm = lambda s, u, schema: {"success_criteria": [{"criterion": "요금표가 보인다", "observable_signal": "월",
                                                          "evidence_ids": []}], "already_met_on_start_page": True}
        specs = task_validator.validate_tasks({"task_candidates": [
            {"task_id": "T-001", "task": "요금표를 확인한다", "confidence": "high", "evidence_ids": ["E-0001"]}]},
            self.EVIDENCE, llm_call=llm)
        spec = specs["task_specs"][0]
        self.assertIn("likely_met_on_start_page", spec["validation"]["warnings"])
        task = diagnosis._task_from_spec(spec)
        self.assertEqual((task["enabled"], task["status"], task["predicted_met_on_start"]), (False, "off", True))

    def test_user_task_without_evidence_is_validated_not_rejected(self):
        llm = lambda s, u, schema: {"success_criteria": [{"criterion": "환불 규정이 보인다", "observable_signal": "환불",
                                                          "evidence_ids": []}], "already_met_on_start_page": False}
        specs = task_validator.validate_tasks({"task_candidates": [
            {"task_id": "U-001", "task": "환불 규정을 확인한다", "source": "user", "evidence_ids": [], "confidence": "medium"},
            {"task_id": "U-002", "task": "로그인해서 주문한다", "source": "user", "evidence_ids": [], "confidence": "medium"}]},
            self.EVIDENCE, llm_call=llm)
        by = {s["task_id"]: s for s in specs["task_specs"]}
        self.assertEqual(by["U-001"]["status"], "accepted")
        self.assertEqual(by["U-001"]["goal"], "환불 규정을 확인한다")
        self.assertEqual(by["U-002"]["status"], "rejected")


class SecondRoundTest(unittest.TestCase):
    """R1 재검증(수정 확인)에서 나온 회귀·부분 수정."""

    def test_corrupted_specs_file_does_not_block_runs(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root)
        worker, _, diag = prepared(root, store, engine)
        did = diag["diagnosis_id"]
        (store.dir(did) / "task_specs.json").write_text('{"task_specs": [{"task_id": "U-0', encoding="utf-8")
        self.assertIsNone(store.load_spec(did, "U-001"))
        store.update(did, lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"], "new_goals": ["회사 연락처를 찾는다"]}))
        worker.submit("run", did)
        worker.join_idle(10)
        d = store.load(did)
        self.assertEqual(d["status"], "completed")
        self.assertEqual([t["status"] for t in d["tasks"] if t["status"] not in ("off", "rejected")], ["done", "done"])

    def test_duration_excludes_idle_gap_between_runs(self):
        base = {"diagnosis_id": "D20261028T000000_aaaaaa", "url": "https://s/", "site": "s", "revision": 1, "llm_calls": 0,
                "observation_run_id": None, "status": "completed", "started_at": "2026-10-28T00:00:00+00:00",
                "finished_at": "2026-10-31T00:00:00+00:00", "active_seconds": 240,
                "tasks": [{"task_id": "T-001", "status": "error", "enabled": True, "goal": "g", "original_goal": "g", "source": "discovery"}]}
        urls = {"screenshot": lambda *a: "", "observation": lambda r: "", "task": lambda *a: "", "diagnosis": lambda x: ""}
        self.assertEqual(diagnosis_view.build(Path(tempfile.mkdtemp()), dict(base), urls)["duration"], "4분 0초")
        d = json.loads(json.dumps(base))
        diagnosis.resume(d)
        self.assertNotIn("finished_at", d)  # 다시 수행하는 동안 지난 종료 시각을 쓰지 않는다

    def test_budget_errors_are_not_retried_and_are_named(self):
        from src import step_friction_analyzer as sfa
        calls = []

        def fn():
            calls.append(1)
            raise llm_client.LLMBudgetError("이 진단의 LLM 호출 상한(0회)에 도달해 더 수행하지 않았습니다.")

        sfa._with_retry(fn, lambda r: [])
        self.assertEqual(len(calls), 1)
        msg = "이 진단의 LLM 호출 상한(3회)에 도달해 더 수행하지 않았습니다."
        self.assertEqual(diagnosis.friendly_error(llm_client.LLMBudgetError(msg)), msg)

    def test_budget_during_user_task_validation_is_skipped(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root)

        def boom(diag, tasks):
            raise llm_client.LLMBudgetError("이 진단의 LLM 호출 상한(3회)에 도달해 더 수행하지 않았습니다.")

        engine.validate_user_tasks = boom
        worker, _, diag = prepared(root, store, engine)
        store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(d, {"enabled": [], "new_goals": ["회사 연락처를 찾는다"]}))
        worker.submit("run", diag["diagnosis_id"])
        worker.join_idle(10)
        u = next(t for t in store.load(diag["diagnosis_id"])["tasks"] if t["task_id"] == "U-001")
        self.assertEqual(u["status"], "skipped_budget")

    def test_hourly_safety_net_covers_diagnosis_calls(self):
        with patch.dict(os.environ, {"DETOUR_MAX_LLM_CALLS_PER_HOUR": "2"}), patch.object(llm_client, "_recent_calls", []):
            with llm_client.call_budget(100):
                llm_client._reserve_call()
                llm_client._reserve_call()
                with self.assertRaises(llm_client.LLMBudgetError):
                    llm_client._reserve_call()

    def test_route_ends_at_arrival_when_run_stopped_on_a_click(self):
        journey = [{"title": "홈", "action": "click", "label": "‘고객지원’ 클릭", "effect": "navigation"},
                   {"title": "고객지원", "action": "click", "label": "‘요금 안내’ 클릭", "effect": "navigation"}]
        stops = diagnosis_view.route_stops(journey, {"title": "요금표"})
        self.assertEqual([s["title"] for s in stops], ["홈", "고객지원", "요금표"])
        finished = journey[:1] + [{"title": "고객지원", "action": "finish_success", "label": "", "effect": None}]
        self.assertEqual(len(diagnosis_view.route_stops(finished, {"title": "고객지원"})), 2)

    def test_rejected_naming_and_counts_agree(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root)
        worker, _, diag = prepared(root, store, engine)
        did = diag["diagnosis_id"]
        store.update(did, lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"], "new_goals": ["로그인해서 주문한다"]}))
        worker.submit("run", did)
        worker.join_idle(10)
        self.assertEqual(diagnosis.KIND_TEXT["rejected"], diagnosis.TASK_STATUS_TEXT["rejected"])
        client = web_app.app.test_client()
        with patch("src.web_app.PROJECT_ROOT", root), patch.object(diagnosis, "runtime", lambda r: (store, worker)):
            body = client.get(f"/d/{did}").data.decode("utf-8")
        # 칩 1 + 막대의 화면 낭독기 설명 1(D-104) + 켜서 시작한 과제 행 1(탐색 단계 거절 T-003은 행 없음)
        self.assertEqual(body.count("AI가 수행할 수 없는 과제"), 3)
        self.assertNotIn("검증 거절", body)
        self.assertIn('class="result-goal-link"', body)  # 행 전체가 아니라 과제 문장만 링크

    def test_run_detail_links_back_to_its_diagnosis(self):
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        worker, _, diag = prepared(root, store)
        did = diag["diagnosis_id"]
        store.update(did, lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"]}))
        worker.submit("run", did)
        worker.join_idle(10)
        pid = store.load(did)["tasks"][0]["path_run_id"]
        client = web_app.app.test_client()
        with patch("src.web_app.PROJECT_ROOT", root), patch.object(diagnosis, "runtime", lambda r: (store, worker)):
            body = client.get(f"/runs/{pid}").data.decode("utf-8")
            missing_resp = client.get("/d/D20990101T000000_abcdef")
            missing = missing_resp.data.decode("utf-8")
        self.assertIn(f"/d/{did}", body)
        # 탭 제목은 DETOUR AI로 고정(2026-11-15). 페이지별 제목은 공유 미리보기(og:title)에 남는다
        self.assertEqual(missing_resp.status_code, 404)
        self.assertIn('og:title" content="찾을 수 없음', missing)


class ThirdRoundTest(unittest.TestCase):
    """세 번째 확인(단일 검증자)에서 나온 N1~N10."""

    def test_restart_recovery_does_not_count_downtime(self):  # N1
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        d = store.create("https://s.example/")
        did = d["diagnosis_id"]

        def running(x):
            x["status"] = "running"
            x["run_started_at"] = "2026-10-28T00:00:00+00:00"

        store.update(did, running)
        saved = store.load(did)
        saved["updated_at"] = "2026-10-28T00:03:00+00:00"  # 마지막 저장 3분 뒤 서버가 꺼졌다
        (store.dir(did) / "diagnosis.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        diagnosis.DiagnosisStore(root).recover_interrupted()
        self.assertEqual(store.load(did)["active_seconds"], 180)

    def test_run_detail_task_link_only_when_done(self):  # N2
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        d = store.create("https://s.example/")
        store.update(d["diagnosis_id"], lambda x: x["tasks"].append(
            {"task_id": "T-001", "status": "skipped_budget", "path_run_id": "P1", "goal": "g", "enabled": True}))
        parent = diagnosis.find_by_path_run(store, "P1")
        self.assertFalse(parent["task_done"])

    def test_hourly_cap_message_and_remaining_tasks_skipped(self):  # N4
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        engine = ScriptedEngine(root)
        hourly = "최근 1시간의 LLM 호출이 안전 상한(600회)에 도달했습니다. 잠시 뒤 다시 시도해 주세요."
        calls = []

        def boom(*a, **k):
            calls.append(1)
            raise llm_client.LLMBudgetError(hourly)

        engine.run_task = boom
        worker, _, diag = prepared(root, store, engine)
        store.update(diag["diagnosis_id"], lambda x: diagnosis.apply_task_review(x, {"enabled": ["T-001", "T-002"]}))
        worker.submit("run", diag["diagnosis_id"])
        worker.join_idle(10)
        tasks = store.load(diag["diagnosis_id"])["tasks"][:2]
        self.assertEqual([t["status"] for t in tasks], ["skipped_budget", "skipped_budget"])
        self.assertEqual(tasks[0]["error"], hourly)
        self.assertEqual(len(calls), 1)  # 상한에 닿은 뒤에는 다음 과제의 브라우저를 띄우지 않는다

    def test_process_cap_checked_before_hourly_and_not_retried(self):  # N5, N10
        from src import path_executor
        with patch.object(llm_client, "_call_count", 10), patch.object(llm_client, "_recent_calls", []), \
                patch.dict(os.environ, {"DETOUR_MAX_LLM_CALLS": "10", "DETOUR_MAX_LLM_CALLS_PER_HOUR": "abc"}):
            with self.assertRaises(llm_client.LLMBudgetError):
                llm_client._reserve_call()
            self.assertEqual(llm_client._recent_calls, [])  # 거절된 호출이 시간당 창을 차지하지 않는다
            tries = []

            def llm(*a):
                tries.append(1)
                llm_client._reserve_call()

            path_executor._decide_step(llm, "s", "u", {}, set())
            self.assertEqual(len(tries), 1)

    def test_other_corruptions_of_specs_file(self):  # N6
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        d = store.create("https://s.example/")
        path = store.dir(d["diagnosis_id"]) / "task_specs.json"
        path.write_bytes('{"task_specs": [{"task_id": "U-001", "goal": "회'.encode("utf-8")[:-1])
        self.assertIsNone(store.load_spec(d["diagnosis_id"], "U-001"))
        path.write_text("[]", encoding="utf-8")
        store.save_specs(d["diagnosis_id"], {"task_specs": [{"task_id": "U-001"}]})
        self.assertIsNotNone(store.load_spec(d["diagnosis_id"], "U-001"))

    def test_no_duplicate_terminal_when_last_click_not_executed(self):  # N7
        journey = [{"title": "홈", "action": "click", "label": "‘고객지원’ 클릭", "effect": "navigation"},
                   {"title": "고객지원", "action": "click", "label": "‘요금’ 클릭", "effect": None}]
        self.assertEqual([s["title"] for s in diagnosis_view.route_stops(journey, {"title": "고객지원"})], ["홈", "고객지원"])
        self.assertEqual(diagnosis_view.route_stops(journey[:1], {"title": ""})[-1]["title"], "도착 화면")

    def test_home_progress_matches_diagnosis_page(self):  # N8
        root, store = new_store()
        self.addCleanup(shutil.rmtree, root, True)
        d = store.create("https://s.example/")
        d.update(status="running", tasks=[{"task_id": "T-001", "status": "running", "enabled": True},
                                          {"task_id": "U-001", "status": "rejected", "enabled": True}])
        urls = {"screenshot": lambda *a: "", "observation": lambda r: "", "task": lambda *a: "", "diagnosis": lambda x: ""}
        self.assertEqual(diagnosis_view.home_cards(root, [d], urls)[0]["progress"], "1/2")

    def test_resume_clears_task_times(self):
        d = {"status": "interrupted", "llm_calls": 3, "max_calls": 120,
             "tasks": [{"task_id": "T-001", "status": "error", "enabled": True, "started_at": "x", "finished_at": "y"}]}
        diagnosis.resume(d)
        self.assertNotIn("finished_at", d["tasks"][0])
        self.assertNotIn("started_at", d["tasks"][0])
