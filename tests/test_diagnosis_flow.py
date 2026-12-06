"""사이트 진단(R1) 흐름 — 작업 스레드·상태 저장·과제 검토·비용 상한·중단 복구·리포트 집계.

브라우저와 LLM 대신 동작을 통제할 수 있는 엔진을 끼운다. 실제 파이프라인 연결은
tests/test_diagnosis_e2e.py(실제 Chromium + 로컬 fixture + fake LLM)에서 검증한다.
"""

import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

import pytest

from src import diagnosis

pytestmark = pytest.mark.unit


def write_run(root: Path, pid: str, verdict="SUCCESS", clicks=1, findings_dead=False):
    """result_view가 읽는 최소 실행 파일(path_result + judgement)."""
    steps = []
    for i in range(clicks):
        effect = "no_observable_change" if findings_dead and i == 0 else "navigation"
        steps.append({"step_no": i + 1, "url": f"https://s.example/{i}", "title": f"p{i}", "action": "click",
                      "element_text": f"메뉴{i}", "outcome": {"action_effect": effect}})
    steps.append({"step_no": clicks + 1, "url": "https://s.example/end", "title": "end",
                  "action": "finish_success" if verdict == "SUCCESS" else "finish_failure"})
    d = root / "data" / "path_runs" / pid
    d.mkdir(parents=True)
    (d / "path_result.json").write_text(json.dumps({
        "path_run_id": pid, "task": "t", "start_url": "https://s.example/", "status": "success",
        "success": verdict == "SUCCESS", "steps": steps, "total_steps": len(steps), "model": "gpt-test"}), encoding="utf-8")
    j = root / "data" / "judgements" / pid
    j.mkdir(parents=True)
    (j / "judgement.json").write_text(json.dumps({
        "judgement": {"verdict": verdict, "criteria_results": [], "notes": []},
        "failure_classification": {"category": "potential_ux_friction" if verdict == "FAILURE" else None,
                                   "confidence": "low", "rationale": "r", "alternative_explanations": []}}), encoding="utf-8")


class ScriptedEngine:
    """prepare/run_task 결과를 테스트가 정한다. run_task마다 실제 결과 파일도 쓴다."""

    def __init__(self, root, tasks=None, outcomes=None, calls_per_task=10, fail_prepare=None, gate=None):
        self.root = root
        self.tasks = tasks if tasks is not None else [
            {"task_id": "T-001", "goal": "요금을 비교한다", "status": "accepted", "validation": {"issues": [], "warnings": []}},
            {"task_id": "T-002", "goal": "환불 규정을 확인한다", "status": "accepted", "validation": {"issues": [], "warnings": []}},
            {"task_id": "T-003", "goal": "로그인한다", "status": "rejected",
             "validation": {"issues": ["requires_restricted_action"], "warnings": []}},
            {"task_id": "T-004", "goal": "목록을 살펴본다", "status": "needs_review",
             "validation": {"issues": [], "warnings": ["likely_met_on_start_page"]}},
        ]
        self.outcomes = outcomes or {}
        self.calls = 0
        self.calls_per_task = calls_per_task
        self.fail_prepare = fail_prepare
        self.gate = gate
        self.ran = []
        self.validated_user = []

    def calls_made(self):
        return self.calls

    def prepare(self, diag, set_stage):
        set_stage("discover")
        set_stage("validate")
        self.calls += 3
        if self.fail_prepare:
            raise self.fail_prepare
        diag["observation_run_id"] = "RUN1"
        diag["start_url"] = diag["url"]
        diag["tasks"] = [diagnosis._task_from_spec({**s, "source": "discovery"}) for s in self.tasks]

    def validate_user_tasks(self, diag, tasks):
        self.validated_user.extend(t["goal"] for t in tasks)
        specs = []
        for t in tasks:
            rejected = "로그인" in t["goal"]
            specs.append({"task_id": t["task_id"], "goal": t["goal"], "status": "rejected" if rejected else "accepted",
                          "success_criteria": [] if rejected else [{"criterion_id": "SC-1", "criterion": "c"}],
                          "validation": {"issues": ["requires_restricted_action"] if rejected else [], "warnings": []}})
        return {"task_specs": specs}

    def load_original_spec(self, diag, task_id):
        return {"task_id": task_id, "goal": "x", "success_criteria": [{"criterion_id": "SC-1"}]}

    def run_task(self, diag, task, spec, path_run_id, on_step, set_phase):
        if self.gate:
            self.gate.wait(5)
        self.ran.append((task["task_id"], task["goal"], spec["goal"] if "goal" in spec else None))
        on_step({"step_no": 1, "title": "홈", "action": "click", "element_text": "요금", "action_effect": "navigation"})
        self.calls += self.calls_per_task
        behaviour = self.outcomes.get(task["task_id"], "SUCCESS")
        if behaviour == "raise":
            raise RuntimeError("boom")
        verdict, clicks, dead = {"SUCCESS": ("SUCCESS", 1, False), "ZERO": ("SUCCESS", 0, False),
                                 "ZERO_INDET": ("INDETERMINATE", 0, False), "BLOCKED": ("BLOCKED", 1, False),
                                 "FAILURE": ("FAILURE", 2, True)}[behaviour]
        write_run(self.root, path_run_id, verdict, clicks, dead)
        set_phase("judge")
        set_phase("analyze")
        return {"executor_status": "success", "verdict": verdict, "steps": clicks + 1}


class DiagnosisFlowTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = diagnosis.DiagnosisStore(self.root)

    def make(self, engine):
        worker = diagnosis.Worker(self.store, engine)
        diag = self.store.create("https://s.example/")
        worker.submit("prepare", diag["diagnosis_id"])
        self.assertTrue(worker.join_idle(10))
        return worker, self.store.load(diag["diagnosis_id"])

    def start(self, worker, diag, form):
        self.store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(d, form))
        worker.submit("run", diag["diagnosis_id"])
        self.assertTrue(worker.join_idle(10))
        return self.store.load(diag["diagnosis_id"])

    def test_prepare_defaults_rejected_and_met_on_start_off(self):  # AC-11
        _, diag = self.make(ScriptedEngine(self.root))
        self.assertEqual(diag["status"], "ready")
        by = {t["task_id"]: t for t in diag["tasks"]}
        self.assertEqual((by["T-001"]["status"], by["T-001"]["enabled"]), ("pending", True))
        self.assertEqual(by["T-003"]["status"], "rejected")
        self.assertEqual((by["T-004"]["status"], by["T-004"]["enabled"]), ("off", False))
        self.assertTrue(by["T-004"]["predicted_met_on_start"])

    def test_start_is_queued_and_returns_before_work(self):  # AC-1
        gate = threading.Event()
        worker, diag = self.make(ScriptedEngine(self.root, gate=gate))
        self.store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(d, {"enabled": ["T-001"]}))
        worker.submit("run", diag["diagnosis_id"])
        # 작업은 게이트에서 멈춰 있지만 저장된 상태는 이미 대기/수행 중이다
        state = self.store.load(diag["diagnosis_id"])
        self.assertIn(state["status"], ("queued", "running"))
        gate.set()
        self.assertTrue(worker.join_idle(10))
        self.assertEqual(self.store.load(diag["diagnosis_id"])["status"], "completed")

    def test_off_tasks_not_run_and_edited_goal_is_revalidated(self):  # AC-6
        engine = ScriptedEngine(self.root)
        worker, diag = self.make(engine)
        diag = self.start(worker, diag, {"enabled": ["T-001", "T-002"], "goal": {"T-002": "환불 받는 방법을 찾는다"},
                                         "new_goals": ["회사 연락처를 찾는다"]})
        ran = [r[0] for r in engine.ran]
        self.assertEqual(ran, ["T-001", "T-002", "U-001"])
        # 판정에 쓴 성공 기준: 고치지 않은 T-001은 원래 기준, 고친 T-002와 추가한 U-001은 다시 만든 기준
        self.assertEqual([r[2] for r in engine.ran], ["x", "환불 받는 방법을 찾는다", "회사 연락처를 찾는다"])
        self.assertEqual(engine.validated_user, ["환불 받는 방법을 찾는다", "회사 연락처를 찾는다"])
        by = {t["task_id"]: t for t in diag["tasks"]}
        self.assertEqual(by["T-004"]["status"], "off")
        self.assertEqual(by["T-002"]["goal"], "환불 받는 방법을 찾는다")
        specs = json.loads((self.store.dir(diag["diagnosis_id"]) / "task_specs.json").read_text(encoding="utf-8"))
        self.assertEqual({s["task_id"] for s in specs["task_specs"]}, {"T-002", "U-001"})

    def test_user_task_rejected_by_validator_is_not_run(self):
        engine = ScriptedEngine(self.root)
        worker, diag = self.make(engine)
        diag = self.start(worker, diag, {"enabled": ["T-001"], "new_goals": ["로그인해서 주문한다"]})
        self.assertEqual([r[0] for r in engine.ran], ["T-001"])
        self.assertEqual(next(t for t in diag["tasks"] if t["task_id"] == "U-001")["status"], "rejected")

    def test_one_task_error_does_not_stop_others(self):  # AC-7
        engine = ScriptedEngine(self.root, outcomes={"T-001": "raise"})
        worker, diag = self.make(engine)
        diag = self.start(worker, diag, {"enabled": ["T-001", "T-002"]})
        by = {t["task_id"]: t for t in diag["tasks"]}
        self.assertEqual(by["T-001"]["status"], "error")
        self.assertEqual(by["T-001"]["error"], "예상하지 못한 오류로 중단됐습니다.")
        self.assertEqual(by["T-002"]["status"], "done")
        self.assertEqual(diag["status"], "completed")

    def test_budget_skips_remaining_tasks(self):  # AC-10
        engine = ScriptedEngine(self.root, calls_per_task=60)
        worker, diag = self.make(engine)
        # 준비 3회 → 과제1 전: 3+35 ≤ 90 실행(→63) → 과제2 전: 63+35 > 90 건너뜀
        self.store.update(diag["diagnosis_id"], lambda d: d.update(max_calls=90))
        diag = self.start(worker, self.store.load(diag["diagnosis_id"]), {"enabled": ["T-001", "T-002"]})
        by = {t["task_id"]: t for t in diag["tasks"]}
        self.assertEqual(by["T-001"]["status"], "done")
        self.assertEqual(by["T-002"]["status"], "skipped_budget")
        self.assertEqual(diag["llm_calls"], 3 + 60)

    def test_live_progress_and_phase_are_saved(self):  # AC-3 데이터
        gate = threading.Event()
        engine = ScriptedEngine(self.root)
        worker, diag = self.make(engine)
        seen = []
        original = engine.run_task

        def spy(d, task, spec, pid, on_step, set_phase):
            def wrapped(step):
                on_step(step)
                seen.append(self.store.load(d["diagnosis_id"])["tasks"][0].get("live"))
            return original(d, task, spec, pid, wrapped, set_phase)

        engine.run_task = spy
        self.start(worker, diag, {"enabled": ["T-001"]})
        self.assertEqual(seen[0]["label"], "‘요금’ 클릭")
        self.assertEqual(seen[0]["effect"], "페이지 이동")

    def test_interrupted_on_restart_keeps_finished_results(self):  # AC-8
        engine = ScriptedEngine(self.root)
        worker, diag = self.make(engine)
        diag = self.start(worker, diag, {"enabled": ["T-001"]})
        # 진행 중에 프로세스가 죽은 상황을 만든다
        def crash(d):
            d["status"] = "running"
            d["tasks"][1].update(status="running", enabled=True)
        self.store.update(diag["diagnosis_id"], crash)
        self.assertEqual(diagnosis.DiagnosisStore(self.root).recover_interrupted(), 1)
        diag = self.store.load(diag["diagnosis_id"])
        self.assertEqual(diag["status"], "interrupted")
        self.assertEqual(diag["tasks"][0]["status"], "done")
        self.assertEqual(diag["tasks"][1]["status"], "interrupted")
        # 이어서 진행하면 남은 과제만 수행한다
        self.store.update(diag["diagnosis_id"], diagnosis.resume)
        worker.submit("run", diag["diagnosis_id"])
        self.assertTrue(worker.join_idle(10))
        self.assertEqual([r[0] for r in engine.ran], ["T-001", "T-002"])

    def test_prepare_failure_is_friendly(self):
        from src.llm_client import LLMClientError
        _, diag = self.make(ScriptedEngine(self.root, fail_prepare=LLMClientError("OpenAI 사용 한도/잔액 부족(429 insufficient_quota): 결제·사용 한도를 확인하세요.\n상세")))
        self.assertEqual(diag["status"], "failed")
        self.assertEqual(diag["error"], "OpenAI 사용 한도/잔액 부족(429 insufficient_quota): 결제·사용 한도를 확인하세요.")

    def test_review_validation_errors(self):
        _, diag = self.make(ScriptedEngine(self.root))
        with self.assertRaises(diagnosis.ReviewError):
            diagnosis.apply_task_review(dict(diag), {"enabled": []})
        many = {"enabled": ["T-001", "T-002"], "new_goals": ["a1 과제", "a2 과제", "a3 과제", "a4 과제"]}
        with self.assertRaises(diagnosis.ReviewError):
            diagnosis.apply_task_review(json.loads(json.dumps(diag)), many)


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = diagnosis.DiagnosisStore(self.root)

    def run_all(self, outcomes):
        engine = ScriptedEngine(self.root, outcomes=outcomes)
        worker = diagnosis.Worker(self.store, engine)
        diag = self.store.create("https://s.example/")
        worker.submit("prepare", diag["diagnosis_id"])
        worker.join_idle(10)
        self.store.update(diag["diagnosis_id"], lambda d: diagnosis.apply_task_review(
            d, {"enabled": ["T-001", "T-002", "T-004"]}))
        worker.submit("run", diag["diagnosis_id"])
        worker.join_idle(10)
        return self.store.load(diag["diagnosis_id"])

    def test_success_count_rules(self):  # AC-4
        diag = self.run_all({"T-001": "SUCCESS", "T-002": "FAILURE", "T-004": "ZERO"})
        r = diagnosis.build_report(self.root, diag)
        self.assertEqual(r["counts"]["reached"], 1)
        self.assertEqual(r["counts"]["not_reached"], 1)
        self.assertEqual(r["counts"]["no_navigation"], 1)
        # D-104: 시작 페이지에서 독립 판정이 SUCCESS로 본 과제도 성공 기준 충족이다(클릭 수가 아니라 판정 결과로 센다)
        self.assertEqual(r["headline"], "과제 3개 중 2개가 성공 기준을 충족했습니다")

    def test_shared_record_shape_summary_is_one_aggregation(self):
        """공유 기록 재현(D-104, 2026-12-05 삼성 리포트와 같은 모양): 다른 페이지에서 충족 1 · 시작 페이지에서 충족 1 · 미충족 1.
        상단 문구·숫자·막대·칩·화면 낭독기 설명·과제별 표시가 모두 같은 집계에서 나온다."""
        diag = self.run_all({"T-001": "FAILURE", "T-002": "SUCCESS", "T-004": "ZERO"})
        r = diagnosis.build_report(self.root, diag)
        sm = r["summary"]
        self.assertEqual((sm["total"], sm["met"]), (3, 2))
        self.assertEqual(r["headline"], "과제 3개 중 2개가 성공 기준을 충족했습니다")
        self.assertEqual([(c["label"], c["n"]) for c in sm["chips"]],
                         [("다른 페이지에서 충족", 1), ("시작 페이지에서 충족", 1), ("미충족", 1)])
        self.assertEqual(sm["bar"], {"ok": 2, "no": 1, "hold": 0, "mute": 0})
        self.assertEqual(sm["aria"], "과제 3개 중 성공 기준 충족 2개. 다른 페이지에서 충족 1개, 시작 페이지에서 충족 1개, 미충족 1개")
        by = {row["task"]["task_id"]: row for row in r["rows"]}
        self.assertEqual((by["T-001"]["kind_text"], by["T-002"]["kind_text"], by["T-004"]["kind_text"]),
                         ("미충족", "다른 페이지에서 충족", "시작 페이지에서 충족"))
        # 세부 기록은 그대로: 원래 분류(kind) 수와 판정 코드
        self.assertEqual((r["counts"]["reached"], r["counts"]["not_reached"], r["counts"]["no_navigation"]), (1, 1, 1))

    def test_summary_keeps_undetermined_blocked_and_error_apart(self):
        """판정 불가·안전 정책 중단·수행 오류는 충족으로도 미충족으로도 세지 않는다. 클릭 0회라도 판정이 없으면 충족이 아니다."""
        diag = self.run_all({"T-001": "ZERO_INDET", "T-002": "FAILURE", "T-004": "raise"})
        r = diagnosis.build_report(self.root, diag)
        sm = r["summary"]
        self.assertEqual((sm["total"], sm["met"]), (3, 0))
        keys = {c["key"]: (c["n"], c["tone"]) for c in sm["chips"]}
        self.assertEqual(keys, {"undetermined": (1, "mute"), "not_reached": (1, "no"), "error": (1, "mute")})
        self.assertEqual(sm["bar"], {"ok": 0, "no": 1, "hold": 0, "mute": 2})
        self.assertEqual(r["headline"], "과제 3개 중 0개가 성공 기준을 충족했습니다")
        # 로그인·안전 정책 중단은 노란 칸으로 따로 센다(충족·미충족 어느 쪽도 아님)
        b = diagnosis.report_summary({"blocked": 1, "met_after_move": 1})
        self.assertEqual((b["met"], b["bar"]["hold"], b["chips"][-1]["label"]), (1, 1, "로그인·안전 정책으로 멈춤"))

    def test_outcome_bucket_needs_success_verdict_for_start_page(self):
        self.assertEqual(diagnosis.outcome_bucket("no_navigation", "SUCCESS"), "met_on_start")
        self.assertEqual(diagnosis.outcome_bucket("no_navigation", "NONE"), "start_unjudged")
        self.assertEqual(diagnosis.outcome_bucket("no_navigation", None), "start_unjudged")
        self.assertEqual(diagnosis.outcome_bucket("reached", "SUCCESS"), "met_after_move")
        for k in ("not_reached", "blocked", "undetermined", "missing", "error", "skipped", "interrupted", "rejected"):
            self.assertEqual(diagnosis.outcome_bucket(k, "FAILURE"), k)
            self.assertIn(k, diagnosis.SUMMARY_TEXT)
        sm = diagnosis.report_summary({"start_unjudged": 1, "met_on_start": 0})
        self.assertEqual((sm["total"], sm["met"], sm["bar"]["mute"]), (1, 0, 1))

    def test_top_issues_order_measured_first(self):  # AC-5
        diag = self.run_all({"T-001": "SUCCESS", "T-002": "FAILURE", "T-004": "ZERO"})
        r = diagnosis.build_report(self.root, diag)
        bases = [f["basis"] for f in r["top_issues"]]
        self.assertEqual(bases, sorted(bases, key=lambda b: diagnosis.BASIS_ORDER[b]))
        self.assertEqual((r["top_issues"][0]["basis"], r["top_issues"][0]["task_id"]), ("measured", "T-002"))
        self.assertNotIn("이번 실행에서는 눈에 띄는 걸림돌이 없었습니다", [f["title"] for f in r["top_issues"]])

    def test_human_review_is_separate_and_counted(self):  # AC-9
        diag = self.run_all({"T-001": "SUCCESS", "T-002": "FAILURE", "T-004": "SUCCESS"})
        pid = diag["tasks"][0]["path_run_id"]
        judgement_before = (self.root / "data" / "judgements" / pid / "judgement.json").read_text(encoding="utf-8")
        diagnosis.save_review(self.root, pid, "disagree", "  도착 화면에 요금표가 없다  ", "SUCCESS")
        diagnosis.save_review(self.root, diag["tasks"][1]["path_run_id"], "agree", "", "FAILURE")
        diagnosis.save_review(self.root, diag["tasks"][3]["path_run_id"], "unsure", "", "SUCCESS")
        r = diagnosis.build_report(self.root, diag)
        self.assertEqual((r["reviewed"], r["agreed"], r["disagreed"]), (3, 1, 1))
        self.assertEqual(diagnosis.review_agreement(self.root)["rate"], 50)  # 보류는 분모에서 뺀다
        self.assertEqual((self.root / "data" / "judgements" / pid / "judgement.json").read_text(encoding="utf-8"),
                         judgement_before)
        self.assertEqual(diagnosis.load_review(self.root, pid)["reason"], "도착 화면에 요금표가 없다")
        with self.assertRaises(diagnosis.ReviewError):
            diagnosis.save_review(self.root, pid, "maybe", "", None)

    def test_ids_are_validated(self):
        self.assertFalse(diagnosis.valid_id("../etc"))
        self.assertIsNone(self.store.load("D2026_bad"))
        self.assertTrue(diagnosis.valid_task_id("U-001"))
        self.assertFalse(diagnosis.valid_task_id("T-1/.."))
