"""src/web_app.py에 대한 unittest 테스트.

실제 Playwright/Gemini는 전혀 호출하지 않는다 — Observer/Task Discovery/
Path Executor/Step Friction Analyzer의 공개 함수를 전부 mock으로 대체한다.
Flask의 test_client()로 라우트를 검증한다.

Task Candidate 관련 테스트는 실제 /analyze가 만드는 것과 동일한 구조의
data/task_candidates/<run_id>/task_candidates.json 파일을 임시 디렉터리에
직접 써서 검증한다(mock으로 함수를 대체하지 않음) — 이게 바로
"Web UI Task 연결 버그"(constrained_v0.1.json을 찾다가 실패하던 문제)를
재발 방지하기 위한 핵심 테스트다.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(PROJECT_ROOT))

from src import observer, path_executor, step_friction_analyzer, task_discovery, web_app  # noqa: E402

PATH_RESULT_FIXTURE = {
    "path_run_id": "PATHRUN1",
    "source_observation_run_id": "RUN1",
    "task_method": "constrained",
    "task_id": "T-001",
    "task": "Python 최신 버전을 다운로드한다.",
    "model": "fake-model",
    "start_url": "https://www.python.org/",
    "status": "success",
    "success": True,
    "stop_reason": "테스트용",
    "total_steps": 2,
    "started_at": "2026-01-01T00:00:00+00:00",
    "finished_at": "2026-01-01T00:00:10+00:00",
    "total_duration_ms": 100.0,
    "total_llm_ms": 50.0,
    "total_browser_ms": 50.0,
    "steps": [
        {
            "step_no": 1,
            "url": "https://www.python.org/",
            "title": "Welcome to Python.org",
            "action": "click",
            "element_id": "E-0013",
            "element_text": "Downloads",
            "reason": "이동",
            "screenshot_path": "data/path_runs/PATHRUN1/step_001.png",
            "repeated_action_detected": False,
            "outcome": {"action_effect": "navigation"},
            "timing": {},
        },
        {
            "step_no": 2,
            "url": "https://www.python.org/downloads/",
            "title": "Download Python | Python.org",
            "action": "finish_success",
            "element_id": None,
            "element_text": None,
            "reason": "도달",
            "screenshot_path": "data/path_runs/PATHRUN1/step_002.png",
            "repeated_action_detected": False,
            "outcome": None,
            "timing": {},
        },
    ],
}


def _write_task_candidates_file(
    project_root: Path,
    run_id: str,
    task_candidates: list,
    start_url: str = "https://www.python.org/",
    title: str = "Welcome to Python.org",
) -> Path:
    """실제 task_discovery.py의 save_task_candidates()가 만드는 것과 동일한
    구조(run_id/page/method/generated_at/model/task_candidates)로 파일을
    쓴다 — 2026-09-22 실제 E2E 실행에서 확인한 구조를 그대로 옮긴 것이다:
    data/task_candidates/<run_id>/task_candidates.json
    """
    out_dir = project_root / "data" / "task_candidates" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": run_id,
        "page": {"url": start_url, "title": title},
        "method": "llm_single_pass_v0.1",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "model": "fake-model",
        "task_candidates": task_candidates,
    }
    out_path = out_dir / "task_candidates.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    return out_path


DEFAULT_TASK_CANDIDATES = [
    {"task_id": "T-001", "task": "Python 최신 버전을 다운로드한다.", "confidence": "high", "evidence_ids": ["E-1"], "rationale": "r"},
    {"task_id": "T-002", "task": "Python 학습 자료를 찾는다.", "confidence": "medium", "evidence_ids": ["E-2"], "rationale": "r"},
]


def _friction_step(step_no, url, target, goal_candidates, metrics):
    return {
        "step_no": step_no,
        "url": url,
        "goal_candidates": goal_candidates,
        "target": target,
        "metrics": metrics,
        "skipped_reason": None,
    }


def _metrics(findability=62, label=95, competition=46, visual=82):
    return {
        "target_findability": {"score": findability, "reason": "첫 화면 상단에 위치한다."},
        "label_clarity": {"score": label, "reason": "label이 목표와 직접 연결된다."},
        "choice_competition": {"score": competition, "reason": "viewport 안에 경쟁 요소가 있다."},
        "visual_clarity": {"score": visual, "reason": "시각적으로 구분된다."},
    }


def _complete_friction_result():
    return {
        "path_run_id": "PATHRUN1",
        "task": "Python 최신 버전을 다운로드한다.",
        "scoring_version": "heuristic_v0.1",
        "validated_human_metric": False,
        "steps_analyzed": 2,
        "overall": {
            "analysis_complete": True,
            "predicted_findability": 50,
            "label_clarity": 95,
            "choice_clarity": 54,
            "visual_clarity": 82,
            "navigation_effort": 100,
            "estimated_ux_ease": 76,
            "estimated_ux_friction": 24,
            "missing_metrics": [],
        },
        "navigation_effort_detail": {"score": 100, "reason": "click 1회", "click_count": 1},
        "summary": "목표 행동은 'Downloads'로 식별됐다.",
        "steps": [
            _friction_step(
                1,
                "https://www.python.org/",
                {
                    "element_id": "E-0013",
                    "text": "Downloads",
                    "target_type": "next_action",
                    "selection_reason": "Path Executor가 이 Step에서 실제로 클릭한 요소다.",
                },
                None,
                _metrics(62, 100, 46, 90),
            ),
            _friction_step(
                2,
                "https://www.python.org/downloads/",
                {
                    "element_id": "E-0020",
                    "text": "Python 3.14.7",
                    "target_type": "goal_completion",
                    "selection_reason": "Task의 '최신 버전 다운로드'와 가장 직접적으로 대응한다.",
                },
                [
                    {
                        "element_id": "E-0019",
                        "text": "Download Python install manager",
                        "reason": "사용자가 다운로드를 직접 시작할 수 있는 주요 CTA다.",
                    },
                    {
                        "element_id": "E-0020",
                        "text": "Python 3.14.7",
                        "reason": "최신 버전 설치 파일로 직접 연결된다.",
                    },
                ],
                _metrics(37, 90, 46, 75),
            ),
        ],
    }


def _partial_friction_result():
    result = _complete_friction_result()
    result["overall"] = {
        "analysis_complete": False,
        "predicted_findability": 62,
        "label_clarity": None,
        "choice_clarity": 54,
        "visual_clarity": None,
        "navigation_effort": 100,
        "estimated_ux_ease": None,
        "estimated_ux_friction": None,
        "missing_metrics": ["label_clarity", "visual_clarity"],
    }
    result["summary"] = "일부 component를 계산하지 못해 종합 점수는 산출하지 않았다."
    for step in result["steps"]:
        if step["metrics"]:
            step["metrics"]["label_clarity"] = {"score": None, "reason": "Label Clarity 평가 실패: OPENAI_API_KEY 환경변수가 없습니다."}
            step["metrics"]["visual_clarity"] = {"score": None, "reason": "Visual Clarity 평가 실패: OPENAI_API_KEY 환경변수가 없습니다."}
    return result


SUCCESS_JUDGEMENT = {
    "judgement": {"verdict": "SUCCESS", "verification_level": "llm_with_code_quote_check",
                  "criteria_results": [{"criterion": "다운로드 페이지가 열려 있다", "met": "yes", "evidence_quote": "Download"}],
                  "notes": []},
    "failure_classification": {"category": None},
    "human_review": {"status": "not_reviewed"},
}


class WebAppTestCase(unittest.TestCase):
    def setUp(self):
        self.client = web_app.app.test_client()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="web_app_test_"))
        # v0.2: /analyze 뒤 Task Validator, /run-task 뒤 Outcome Judge가 추가됐다. 이 테스트 파일은
        # 라우팅·렌더링을 검증하므로 두 단계를 실제 LLM 없이 통과시키는 가짜로 둔다.
        # (두 단계의 실제 연결은 tests/test_task_validator_judge.py에서 검증한다.)
        for target in ("src.web_app._run_task_validation", "src.web_app._run_judgement"):
            p_ = patch(target, return_value=None)
            p_.start()
            self.addCleanup(p_.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---- 1. index page GET ----

    def test_index_page_get(self):
        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir):
            resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertIn("당신은 AI를 이길 수 있을까요?", body)  # D-085 사람 vs AI 첫 화면: 바뀌는 제목과 별개로 읽히는 고정 제목
        self.assertIn("data-rotator", body)
        self.assertIn("아직은 <em class=\"h\">사람이</em>", body)  # 처음 보이는 문구
        self.assertIn("진단 시작", body)
        self.assertIn('action="/diagnoses"', body)  # R1: 첫 화면은 사이트 진단을 시작한다
        self.assertIn('data-testid="home-empty"', body)  # 진단 기록이 없을 때의 안내

    # ---- 2. invalid URL 거부 ----

    def test_analyze_rejects_invalid_url(self):
        with patch("src.observer.run_observer") as mock_run_observer:
            resp = self.client.post("/analyze", data={"url": "javascript:alert(1)"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("올바른 URL이 아닙니다".encode("utf-8"), resp.data)
        mock_run_observer.assert_not_called()

    def test_analyze_rejects_file_scheme(self):
        with patch("src.observer.run_observer") as mock_run_observer:
            resp = self.client.post("/analyze", data={"url": "file:///etc/passwd"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("올바른 URL이 아닙니다".encode("utf-8"), resp.data)
        mock_run_observer.assert_not_called()

    # ---- 3. Analyze 제출 후 Task 목록 렌더링 ----

    def test_analyze_renders_task_list(self):
        with patch("src.observer.run_observer") as mock_run_observer, \
             patch("src.task_discovery.run_for_run_id") as mock_run_td:
            mock_run_observer.return_value = {"run_id": "RUN1", "run_dir": Path("x"), "element_count": 1, "excluded_count": 0, "content_block_count": 1}
            mock_run_td.return_value = {
                "result": {
                    "page": {"url": "https://www.python.org/", "title": "Welcome to Python.org"},
                    "task_candidates": [
                        {"task_id": "T-001", "task": "Python 최신 버전을 다운로드한다.", "confidence": "high", "evidence_ids": ["E-1"], "rationale": "r"},
                        {"task_id": "T-002", "task": "Python 학습 자료를 찾는다.", "confidence": "medium", "evidence_ids": ["E-2"], "rationale": "r"},
                    ],
                },
                "out_path": Path("x"),
            }
            resp = self.client.post("/analyze", data={"url": "https://www.python.org/"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("Python 최신 버전을 다운로드한다.".encode("utf-8"), resp.data)
        self.assertIn("Python 학습 자료를 찾는다.".encode("utf-8"), resp.data)
        self.assertIn(b'value="RUN1"', resp.data)
        self.assertIn(b'value="T-001"', resp.data)
        # 내부 evidence_id/rationale은 기본 화면에 노출하지 않는다.
        self.assertNotIn(b"evidence_ids", resp.data)
        self.assertNotIn(b'"rationale"', resp.data)
        self.assertNotIn(b"deep-link-notice", resp.data)  # 첫 화면 주소에는 경고 없음

    def test_analyze_warns_when_start_url_is_a_deep_page(self):
        """실측: stock.naver.com/market/stock/kr/dividend/revenue(이미 목표 페이지)에서 시작해 클릭 0회로 끝났다."""
        with patch("src.observer.run_observer") as mock_run_observer,              patch("src.task_discovery.run_for_run_id") as mock_run_td:
            mock_run_observer.return_value = {"run_id": "RUN1", "run_dir": Path("x"), "element_count": 1, "excluded_count": 0, "content_block_count": 1}
            mock_run_td.return_value = {"result": {"page": {"url": "https://example.org/a/b", "title": "E"}, "task_candidates": []},
                                        "out_path": Path("x")}
            resp = self.client.post("/analyze", data={"url": "https://example.org/a/b"})
        self.assertIn(b"deep-link-notice", resp.data)

    def test_analyze_shows_empty_state_when_no_tasks_found(self):
        with patch("src.observer.run_observer") as mock_run_observer, \
             patch("src.task_discovery.run_for_run_id") as mock_run_td:
            mock_run_observer.return_value = {"run_id": "RUN1", "run_dir": Path("x"), "element_count": 1, "excluded_count": 0, "content_block_count": 1}
            mock_run_td.return_value = {
                "result": {"page": {"url": "https://example.org/", "title": "Example"}, "task_candidates": []},
                "out_path": Path("x"),
            }
            resp = self.client.post("/analyze", data={"url": "https://example.org/"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("뚜렷한 과제 후보를 찾지 못했습니다".encode("utf-8"), resp.data)

    # ---- 4. Task 선택 validation ----

    def test_run_task_requires_task_selection(self):
        resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": ""})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("과제를 선택해 주세요".encode("utf-8"), resp.data)

    def test_run_task_rejects_path_traversal_ids(self):
        with patch("src.web_app.load_web_task_candidate") as mock_load:
            resp = self.client.post("/run-task", data={"run_id": "../../etc", "task_id": "T-001"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("과제를 선택해 주세요".encode("utf-8"), resp.data)
        mock_load.assert_not_called()

    # ---- Task Discovery 연결 버그 회귀 테스트 ----
    # (data/task_candidates/<run_id>/task_candidates.json을 /analyze와 /run-task가
    # 서로 다른 파일로 착각하던 문제 — 실제 파일을 직접 만들어서 검증한다.)

    def test_load_web_task_candidate_reads_real_task_candidates_json(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        task_info = web_app.load_web_task_candidate(self.tmp_dir, "RUN1", "T-001")

        self.assertEqual(task_info["task"], "Python 최신 버전을 다운로드한다.")
        self.assertEqual(task_info["task_id"], "T-001")
        self.assertEqual(task_info["start_url"], "https://www.python.org/")
        self.assertEqual(task_info["task_method"], "constrained")
        self.assertEqual(task_info["source_observation_run_id"], "RUN1")

    def test_load_web_task_candidate_rejects_unknown_task_id(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)
        with self.assertRaises(path_executor.PathExecutorError):
            web_app.load_web_task_candidate(self.tmp_dir, "RUN1", "T-999")

    def test_load_web_task_candidate_rejects_missing_run(self):
        with self.assertRaises(path_executor.PathExecutorError):
            web_app.load_web_task_candidate(self.tmp_dir, "NO-SUCH-RUN", "T-001")

    def test_load_web_task_candidate_rejects_corrupted_json(self):
        out_dir = self.tmp_dir / "data" / "task_candidates" / "RUN1"
        out_dir.mkdir(parents=True)
        (out_dir / "task_candidates.json").write_text("{ 이건 깨진 JSON", encoding="utf-8")

        with self.assertRaises(path_executor.PathExecutorError):
            web_app.load_web_task_candidate(self.tmp_dir, "RUN1", "T-001")

    def test_run_task_route_with_real_file_succeeds_and_calls_execute_path(self):
        # 예전에는 여기서 "constrained_v0.1.json을 찾을 수 없습니다" 오류가 났다.
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE) as mock_execute, \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"):
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertNotIn("찾을 수 없습니다", body)
        self.assertNotIn("constrained_v0.1.json", body)
        mock_execute.assert_called_once()
        called_task_info = mock_execute.call_args[0][2]
        self.assertEqual(called_task_info["task"], "Python 최신 버전을 다운로드한다.")
        self.assertEqual(called_task_info["start_url"], "https://www.python.org/")

    def test_run_task_route_ignores_client_supplied_task_text(self):
        # task text는 hidden field로 보내지 않고(실제로 폼에도 없음), 설령 폼에
        # 임의의 다른 필드를 실어 보내도 서버는 task_candidates.json에서 다시
        # 조회한 값만 사용해야 한다.
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE) as mock_execute, \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"):
            resp = self.client.post(
                "/run-task",
                data={"run_id": "RUN1", "task_id": "T-001", "task": "위조된 Task 문구"},
            )

        self.assertEqual(resp.status_code, 200)
        called_task_info = mock_execute.call_args[0][2]
        self.assertEqual(called_task_info["task"], "Python 최신 버전을 다운로드한다.")
        self.assertNotEqual(called_task_info["task"], "위조된 Task 문구")

    def test_run_task_rejects_unknown_task_id_via_route(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.execute_path") as mock_execute:
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-999"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("선택한 과제를 찾을 수 없습니다".encode("utf-8"), resp.data)
        mock_execute.assert_not_called()

    def test_run_task_rejects_missing_run_directory_via_route(self):
        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.execute_path") as mock_execute:
            resp = self.client.post("/run-task", data={"run_id": "NOSUCHRUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("선택한 과제를 찾을 수 없습니다".encode("utf-8"), resp.data)
        mock_execute.assert_not_called()

    def test_run_task_rejects_corrupted_task_candidates_json_via_route(self):
        out_dir = self.tmp_dir / "data" / "task_candidates" / "RUN1"
        out_dir.mkdir(parents=True)
        (out_dir / "task_candidates.json").write_text("{ 이건 깨진 JSON", encoding="utf-8")

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.execute_path") as mock_execute:
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("선택한 과제를 찾을 수 없습니다".encode("utf-8"), resp.data)
        mock_execute.assert_not_called()

    # ---- 5. result page에서 5개 metric 표시 ----

    def test_result_page_shows_five_metrics_when_complete(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE), \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"), \
             patch("src.web_app._run_judgement", return_value=SUCCESS_JUDGEMENT):
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        # 지표 이름은 사용자 문구(한국어)로, 점수는 접힌 '마찰 지표' 한 곳에만 표시한다(독립 검토 2026-10-29).
        for label in ("찾기 쉬움", "이름의 명확성", "주변 선택지와의 구분", "시각적 구분", "이동 쉬움"):  # D-109: 모든 지표를 높을수록 쉬움으로
            self.assertIn(label, body)
        self.assertIn("종합 쉬움 추정", body)
        self.assertIn('<span class="big-score">76</span>', body)
        self.assertNotIn("Estimated UX Ease", body)  # Ease는 Friction의 보수(100-x)라 중복 표시하지 않는다
        self.assertIn("heuristic_v0.1", body)

    def test_result_page_withholds_composite_without_independent_verdict(self):
        """판정이 없는 실행(판정 단계 실패·이전 버전)에는 종합 점수를 내지 않는다(독립 검토: v0.1 실패 실행에 Ease 80 표시)."""
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE), \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"):
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        body = resp.data.decode("utf-8")
        self.assertIn("독립 판정이 없는 실행이라 종합 점수를 내지 않았습니다", body)
        self.assertNotIn("big-score", body)

    # ---- 6. partial analysis 처리 ----

    def test_result_page_shows_partial_analysis_without_fabricating_overall_score(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE), \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_partial_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"), \
             patch("src.web_app._run_judgement", return_value=SUCCESS_JUDGEMENT):
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertIn("일부 지표를 계산하지 못해 종합 점수를 내지 않았습니다", body)
        self.assertIn("이름의 명확성", body)
        self.assertIn("시각적 구분", body)
        # 종합 점수 블록 자체를 렌더링하지 않는다.
        self.assertNotIn("big-score", body)

    # ---- 7. goal_candidates 표시 ----

    def test_result_page_shows_goal_candidates_and_primary_target(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE), \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"):
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertIn("‘Download Python install…’", body)  # 긴 이름은 24자로 자른다
        self.assertIn("Python 3.14.7", body)
        self.assertIn("분석기가 본 목표 후보", body)  # 내부 용어 'Primary target' 대신 사용자 문구
        # Jinja가 작은따옴표를 &#39;로 escape하므로, 따옴표가 없는 부분만 확인한다.
        self.assertIn("가장 직접적으로 대응한다", body)

    # ---- 8. pipeline exception 처리 ----

    def test_path_executor_failure_shows_friendly_error_not_traceback(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", side_effect=path_executor.PathExecutorError("내부 스택트레이스 비밀 정보 XYZ")):
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertIn("과제 수행", body)
        self.assertIn("브라우저 자동화 또는 AI 응답 단계", body)
        # 원본 예외 메시지(내부 정보)를 화면에 그대로 노출하지 않는다.
        self.assertNotIn("내부 스택트레이스 비밀 정보 XYZ", body)

    def test_friction_analyzer_failure_shows_friendly_error(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE), \
             patch("src.step_friction_analyzer.analyze_path_run", side_effect=step_friction_analyzer.StepFrictionAnalyzerError("x")):
            resp = self.client.post("/run-task", data={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("마찰 분석".encode("utf-8"), resp.data)

    def test_task_discovery_failure_shows_friendly_error(self):
        with patch("src.observer.run_observer") as mock_run_observer, \
             patch("src.task_discovery.run_for_run_id", side_effect=task_discovery.TaskDiscoveryError("x")):
            mock_run_observer.return_value = {"run_id": "RUN1", "run_dir": Path("x"), "element_count": 1, "excluded_count": 0, "content_block_count": 1}
            resp = self.client.post("/analyze", data={"url": "https://www.python.org/"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("과제 찾기".encode("utf-8"), resp.data)

    # ---- 9. screenshot 경로 처리 ----

    def test_screenshot_is_served_for_valid_path(self):
        run_dir = self.tmp_dir / "data" / "path_runs" / "PATHRUN_ABC123"
        run_dir.mkdir(parents=True)
        png_bytes = bytes.fromhex("89504e470d0a1a0a")  # PNG 시그니처만 있는 최소 바이트
        (run_dir / "step_001.png").write_bytes(png_bytes)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir):
            resp = self.client.get("/screenshots/PATHRUN_ABC123/step_001.png")
        try:
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data, png_bytes)
        finally:
            resp.close()

    def test_screenshot_rejects_path_traversal(self):
        resp = self.client.get("/screenshots/..%2f..%2fsecrets/step_001.png")
        self.assertEqual(resp.status_code, 404)

    def test_screenshot_rejects_bad_filename(self):
        resp = self.client.get("/screenshots/PATHRUN1/../../etc/passwd")
        self.assertEqual(resp.status_code, 404)

    def test_screenshot_rejects_nonexistent_run(self):
        resp = self.client.get("/screenshots/NOSUCHRUN123/step_001.png")
        self.assertEqual(resp.status_code, 404)

    # ---- 10. /api/analyze (frontend_preview용 JSON API) ----

    def test_api_analyze_rejects_invalid_url(self):
        with patch("src.observer.run_observer") as mock_run_observer:
            resp = self.client.post("/api/analyze", json={"url": "javascript:alert(1)"})
        self.assertEqual(resp.status_code, 400)
        body = resp.get_json()
        self.assertEqual(body["stage"], "입력 확인")
        mock_run_observer.assert_not_called()

    def test_api_analyze_returns_real_field_shape_only(self):
        with patch("src.observer.run_observer") as mock_run_observer, \
             patch("src.task_discovery.run_for_run_id") as mock_run_td:
            mock_run_observer.return_value = {"run_id": "RUN1", "run_dir": Path("x"), "element_count": 1, "excluded_count": 0, "content_block_count": 1}
            mock_run_td.return_value = {
                "result": {
                    "page": {"url": "https://www.python.org/", "title": "Welcome to Python.org"},
                    "task_candidates": DEFAULT_TASK_CANDIDATES,
                },
                "out_path": Path("x"),
            }
            resp = self.client.post("/api/analyze", json={"url": "https://www.python.org/"})

        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["run_id"], "RUN1")
        self.assertEqual(body["page"], {"url": "https://www.python.org/", "title": "Welcome to Python.org"})
        # v0.2: Discovery 필드는 그대로 두고, Task Validator 결과(validation/selectable)만 추가된다.
        # 이 테스트는 Validator를 가짜(None)로 두므로 status는 unvalidated다.
        discovery_fields = {"task_id", "task", "confidence", "evidence_ids", "rationale"}
        self.assertEqual([{k: c[k] for k in discovery_fields} for c in body["task_candidates"]], DEFAULT_TASK_CANDIDATES)
        for candidate in body["task_candidates"]:
            # 프론트가 만들어내면 안 되는 필드(why/ready)와, Executor 전용이 아닌 Judge 전용
            # 정보(success_criteria)는 응답에 없어야 한다.
            self.assertEqual(set(candidate.keys()), discovery_fields | {"validation", "selectable"})
            self.assertNotIn("success_criteria", candidate["validation"])
            self.assertEqual(candidate["validation"]["status"], "unvalidated")

    def test_api_analyze_observer_failure_returns_500_json(self):
        with patch("src.observer.run_observer", side_effect=observer.ObserverError("x")):
            resp = self.client.post("/api/analyze", json={"url": "https://www.python.org/"})
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.get_json()["stage"], "사이트 관찰")

    def test_api_analyze_task_discovery_failure_returns_500_json(self):
        with patch("src.observer.run_observer") as mock_run_observer, \
             patch("src.task_discovery.run_for_run_id", side_effect=task_discovery.TaskDiscoveryError("x")):
            mock_run_observer.return_value = {"run_id": "RUN1", "run_dir": Path("x"), "element_count": 1, "excluded_count": 0, "content_block_count": 1}
            resp = self.client.post("/api/analyze", json={"url": "https://www.python.org/"})
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.get_json()["stage"], "과제 찾기")

    # ---- 11. /api/run-task (frontend_preview용 JSON API) ----

    def test_api_run_task_requires_task_selection(self):
        resp = self.client.post("/api/run-task", json={"run_id": "", "task_id": ""})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["stage"], "입력 확인")

    def test_api_run_task_rejects_path_traversal_ids(self):
        with patch("src.web_app.load_web_task_candidate") as mock_load:
            resp = self.client.post("/api/run-task", json={"run_id": "../../etc", "task_id": "T-001"})
        self.assertEqual(resp.status_code, 400)
        mock_load.assert_not_called()

    def test_api_run_task_returns_real_friction_result_and_steps_view(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)
        friction = _complete_friction_result()

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE) as mock_execute, \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=friction), \
             patch("src.step_friction_analyzer.save_friction_result"):
            resp = self.client.post("/api/run-task", json={"run_id": "RUN1", "task_id": "T-001"})

        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["path_run_id"], "PATHRUN1")
        self.assertEqual(body["start_url"], "https://www.python.org/")
        # friction_result.json을 새로 계산하지 않고 그대로 반환하는지 확인 —
        # 특히 overall.estimated_ux_ease/estimated_ux_friction이 source of truth.
        self.assertEqual(body["friction"]["overall"]["estimated_ux_ease"], 76)
        self.assertEqual(body["friction"]["overall"]["estimated_ux_friction"], 24)
        self.assertEqual(body["friction"]["scoring_version"], "heuristic_v0.1")
        # path_result(title)와 friction_result(metrics)가 step_no로 합쳐졌는지 확인.
        self.assertEqual(len(body["steps_view"]), 2)
        self.assertEqual(body["steps_view"][0]["title"], "Welcome to Python.org")
        self.assertEqual(body["steps_view"][0]["metrics"]["target_findability"]["score"], 62)
        self.assertTrue(body["steps_view"][0]["screenshot_url"].endswith("/screenshots/PATHRUN1/step_001.png"))
        # Task를 클릭했을 때 실제로 어떤 task_id가 넘어갔는지(T-001) execute_path 호출로 검증.
        called_task_info = mock_execute.call_args[0][2]
        self.assertEqual(called_task_info["task_id"], "T-001")

    def test_api_run_task_ignores_client_supplied_task_text(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE) as mock_execute, \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"):
            self.client.post(
                "/api/run-task",
                json={"run_id": "RUN1", "task_id": "T-001", "task": "이것은 클라이언트가 조작한 가짜 task 문구다"},
            )

        called_task_info = mock_execute.call_args[0][2]
        self.assertEqual(called_task_info["task"], "Python 최신 버전을 다운로드한다.")

    def test_api_run_task_path_executor_failure_returns_500_json(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)
        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", side_effect=path_executor.PathExecutorError("내부 스택트레이스 비밀 정보 XYZ")):
            resp = self.client.post("/api/run-task", json={"run_id": "RUN1", "task_id": "T-001"})
        self.assertEqual(resp.status_code, 500)
        body = resp.get_json()
        self.assertEqual(body["stage"], "과제 수행")
        self.assertNotIn("XYZ", body["message"])

    def test_api_run_task_loads_target_bounding_box_from_step_evidence(self):
        """path_executor.py가 이미 써 둔 steps/step_NNN.json evidence에서
        target element_id와 일치하는 bounding_box를 찾아 합치는지 확인한다.
        이 evidence 파일은 실제 path_executor.execute_path()가 만드는 것과
        동일한 구조(elements 배열, 각 요소에 element_id+bounding_box)다."""
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)
        steps_dir = self.tmp_dir / "data" / "path_runs" / "PATHRUN1" / "steps"
        steps_dir.mkdir(parents=True)
        with open(steps_dir / "step_001.json", "w", encoding="utf-8") as f:
            json.dump(
                {
                    "step_no": 1,
                    "url": "https://www.python.org/",
                    "title": "Welcome to Python.org",
                    "elements": [
                        {"element_id": "E-0001", "text": "Other", "bounding_box": {"x": 1, "y": 2, "width": 3, "height": 4}},
                        {
                            "element_id": "E-0013",
                            "text": "Downloads",
                            "bounding_box": {"x": 298.046875, "y": 161.765625, "width": 130.9375, "height": 52.828125},
                        },
                    ],
                    "headings": [],
                },
                f,
            )
        # step 2는 evidence 파일을 일부러 쓰지 않는다 — 없을 때 None으로
        # 빠지는지 함께 확인한다(임의 좌표를 만들어내면 안 된다).

        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE), \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"):
            resp = self.client.post("/api/run-task", json={"run_id": "RUN1", "task_id": "T-001"})

        body = resp.get_json()
        self.assertEqual(
            body["steps_view"][0]["target_bounding_box"],
            {"x": 298.046875, "y": 161.765625, "width": 130.9375, "height": 52.828125},
        )
        self.assertIsNone(body["steps_view"][1]["target_bounding_box"])

    def test_api_run_task_bounding_box_is_none_without_evidence_file(self):
        _write_task_candidates_file(self.tmp_dir, "RUN1", DEFAULT_TASK_CANDIDATES)
        with patch("src.web_app.PROJECT_ROOT", self.tmp_dir), \
             patch("src.path_executor.make_path_run_id", return_value="PATHRUN1"), \
             patch("src.path_executor.execute_path", return_value=PATH_RESULT_FIXTURE), \
             patch("src.step_friction_analyzer.analyze_path_run", return_value=_complete_friction_result()), \
             patch("src.step_friction_analyzer.save_friction_result"):
            resp = self.client.post("/api/run-task", json={"run_id": "RUN1", "task_id": "T-001"})

        body = resp.get_json()
        self.assertIsNone(body["steps_view"][0]["target_bounding_box"])
        self.assertIsNone(body["steps_view"][1]["target_bounding_box"])


if __name__ == "__main__":
    unittest.main()
