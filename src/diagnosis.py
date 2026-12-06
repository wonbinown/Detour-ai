"""사이트 진단(R1, docs/product/specs/R1-site-diagnosis.md).

주소 하나로 과제 여러 개를 수행하고 사이트 리포트로 묶는다. 요청은 즉시 응답하고, 실제 작업은
웹 앱 프로세스 안의 작업 스레드 하나가 대기열 순서대로 처리한다(D-021). 진단 상태는
data/diagnoses/<id>/diagnosis.json에 매 변화마다 저장하므로, 화면은 새로고침해도 이어서 보이고
서버가 중간에 꺼져도 끝난 과제 결과는 남는다.

진단 상태: preparing(관찰·과제 찾기) → ready(과제 검토 대기) → queued → running → completed
          실패: failed(준비 실패), interrupted(서버 재시작 등으로 중단)
과제 상태: pending(켜짐, 아직 안 함) · off(꺼짐) · queued · running · done · error · rejected(검증 거절)
          · skipped_budget(비용 상한) · interrupted

기존 파일은 그대로 쓴다(data/runs, task_candidates, task_specs, path_runs, judgements, friction_analysis).
사용자가 고치거나 추가한 과제의 성공 기준은 data/diagnoses/<id>/task_specs.json에 둔다 — Judge 전용이며
Executor는 읽지 않는다(정보 분리, CLAUDE.md 원칙 2).
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import secrets
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import result_view, reviews

MAX_TASKS = 5
MAX_GOAL_CHARS = 120
DEFAULT_MAX_CALLS = 120          # 진단 1회 LLM 호출 상한(AC-10). DETOUR_DIAGNOSIS_MAX_CALLS로 조정
PER_TASK_CALL_RESERVE = 35       # 과제 1개가 쓸 수 있는 최대 호출 추정(수행 8 + 판정 1 + 마찰 3×8 + 여유)
_ID_RE = re.compile(r"^D[0-9]{8}T[0-9]{6}_[0-9a-f]{6}$")
_TASK_ID_RE = re.compile(r"^[TUS]-[0-9]{3}$")  # T: 과제 찾기, U: 직접 추가, S: 과제 세트(F3)

ACTIVE = ("preparing", "queued", "running")
TASK_FINAL = ("done", "error", "rejected", "skipped_budget", "interrupted", "off")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return "D" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + secrets.token_hex(3)


def valid_id(diagnosis_id: str) -> bool:
    return bool(_ID_RE.fullmatch(diagnosis_id or ""))


def valid_task_id(task_id: str) -> bool:
    return bool(_TASK_ID_RE.fullmatch(task_id or ""))


def max_calls() -> int:
    try:
        return int(os.environ.get("DETOUR_DIAGNOSIS_MAX_CALLS") or DEFAULT_MAX_CALLS)
    except ValueError:
        return DEFAULT_MAX_CALLS


# ---------------------------------------------------------------------------
# 저장소
# ---------------------------------------------------------------------------


class DiagnosisStore:
    """진단 파일 읽기·쓰기. 모든 쓰기는 잠금 + 임시 파일 교체로 한다(작업 스레드와 웹 요청이 함께 쓴다)."""

    def __init__(self, project_root: Path):
        self.root = Path(project_root)
        self._lock = threading.RLock()

    def dir(self, diagnosis_id: str) -> Path:
        return self.root / "data" / "diagnoses" / diagnosis_id

    def _path(self, diagnosis_id: str) -> Path:
        return self.dir(diagnosis_id) / "diagnosis.json"

    def create(self, url: str, workspace_id: str | None = None, mode: str | None = None) -> dict:
        diag = {
            "diagnosis_id": new_id(),
            "url": url,
            "site": urlparse(url).netloc,
            "status": "preparing",
            "stage": "observe",
            "created_at": _now(),
            "updated_at": _now(),
            "revision": 0,
            "observation_run_id": None,
            "tasks": [],
            "error": None,
            "llm_calls": 0,
            "max_calls": max_calls(),
        }
        if workspace_id:  # 로그인 모드(PLAT-01, D-034)에서만. 없으면 ‘이 컴퓨터’ 공간
            diag["workspace_id"] = workspace_id
        if mode == "detailed":  # 상세 진단(D-100). 기본 진단은 키를 두지 않는다(예전 기록과 같은 모양)
            diag["mode"] = "detailed"
        self.save(diag)
        return diag

    def load(self, diagnosis_id: str) -> dict | None:
        if not valid_id(diagnosis_id):
            return None
        with self._lock:
            try:
                return json.loads(self._path(diagnosis_id).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None

    def save(self, diag: dict) -> None:
        with self._lock:
            diag["updated_at"] = _now()
            diag["revision"] = int(diag.get("revision") or 0) + 1
            path = self._path(diag["diagnosis_id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(diag, ensure_ascii=False, indent=2), encoding="utf-8")
            for attempt in range(6):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.05 * (attempt + 1))

    def update(self, diagnosis_id: str, fn) -> dict | None:
        """읽기-수정-쓰기를 잠금 안에서 한 번에 한다. fn이 예외를 내면 아무것도 저장하지 않고 예외를 그대로 낸다."""
        with self._lock:
            diag = self.load(diagnosis_id)
            if diag is None:
                return None
            fn(diag)
            self.save(diag)
            return diag

    def list(self, limit: int = 50, where=None) -> list:
        """최신순. where(진단 → bool)가 있으면 맞는 것만 limit개까지 센다 — 전체 최신 N개를 자른 뒤 거르면
        다른 사용자의 진단이 많을 때 내 오래된 진단이 목록에서 빠진다(D-073)."""
        base = self.root / "data" / "diagnoses"
        if not base.exists():
            return []
        out = []
        for d in sorted((p for p in base.iterdir() if p.is_dir() and valid_id(p.name)), key=lambda p: p.name, reverse=True):
            diag = self.load(d.name)
            if diag and (where is None or where(diag)):
                out.append(diag)
            if len(out) >= limit:
                break
        return out

    def recover_interrupted(self) -> int:
        """프로세스 시작 시 호출: 진행 중이던 진단은 이어서 실행할 주체가 없으므로 '중단됨'으로 바꾼다(AC-8)."""
        count = 0
        for diag in self.list(limit=1000):
            if diag["status"] not in ACTIVE:
                continue

            def mark(d):
                _mark_interrupted(d, "restart")

            self.update(diag["diagnosis_id"], mark)
            count += 1
        return count

    # --- 사용자가 고친·추가한 과제의 성공 기준(Judge 전용) ---
    def _read_specs(self, diagnosis_id: str) -> list:
        try:
            data = json.loads((self.dir(diagnosis_id) / "task_specs.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):  # 없음·JSON 오류·UTF-8 잘림(UnicodeDecodeError도 ValueError)
            return []  # 기준이 없는 것으로 보고 다시 만든다
        specs = data.get("task_specs") if isinstance(data, dict) else None
        return [s for s in specs if isinstance(s, dict) and s.get("task_id")] if isinstance(specs, list) else []

    def save_specs(self, diagnosis_id: str, specs: dict) -> None:
        """task_id 기준으로 기존 기록과 합친다(이미 판정에 쓴 기준을 지우지 않는다). 임시 파일 교체로 원자적으로 쓴다."""
        merged = {s["task_id"]: s for s in self._read_specs(diagnosis_id)}
        for s in specs.get("task_specs", []):
            merged[s["task_id"]] = s
        path = self.dir(diagnosis_id) / "task_specs.json"
        tmp = path.with_suffix(".tmp")
        with self._lock:
            tmp.write_text(json.dumps({**specs, "task_specs": list(merged.values())}, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            os.replace(tmp, path)

    def load_spec(self, diagnosis_id: str, task_id: str) -> dict | None:
        return next((s for s in self._read_specs(diagnosis_id) if s.get("task_id") == task_id), None)


# ---------------------------------------------------------------------------
# 실제 파이프라인 연결 (테스트에서는 같은 메서드를 가진 객체로 바꿔 끼운다)
# ---------------------------------------------------------------------------


class Engine:
    def __init__(self, project_root: Path, headless: bool = True):
        self.root = Path(project_root)
        self.headless = headless

    def calls_made(self) -> int:
        """이 스레드의 작업 범위(진단 1회) 안에서 쓴 호출 수. 범위 밖이면 프로세스 누적."""
        from . import llm_client

        scoped = llm_client.scoped_calls()
        return scoped if scoped is not None else llm_client._call_count

    def prepare(self, diag: dict, set_stage) -> None:
        """관찰 → 과제 발견 → 검증. diag["tasks"]를 채운다."""
        from . import browser_safety, observer, task_discovery, task_validator

        policy = browser_safety.default_policy()
        set_stage("observe")
        t0 = time.monotonic()
        obs = observer.run_observer(diag["url"], headless=self.headless, project_root=self.root, policy=policy,
                                    audit_mode=diag.get("mode") or "basic")
        diag["observation_run_id"] = obs["run_id"]
        timings = diag.setdefault("timings", {})  # 단계별 경과 시간(초). 규칙 검사 시간은 runs/<run>/ui_audit.json의 duration_ms
        timings["observe_s"] = round(time.monotonic() - t0, 1)
        if diag.get("mode") == "detailed":
            from . import visual_review

            if visual_review.enabled():  # 상세 진단의 AI 화면 분석(D-101): 저장한 첫 화면·요소로 1회. 실패해도 진단은 계속
                t0 = time.monotonic()
                visual_review.run(self.root, obs["run_id"])
                timings["visual_s"] = round(time.monotonic() - t0, 1)
        set_stage("discover")
        t0 = time.monotonic()
        td = task_discovery.run_for_run_id(self.root, obs["run_id"])["result"]
        timings["discover_s"] = round(time.monotonic() - t0, 1)
        set_stage("validate")
        evidence = task_discovery.load_evidence(self.root / "data" / "runs" / obs["run_id"] / "evidence.json")
        specs = task_validator.validate_tasks(td, task_discovery.trim_evidence(evidence))
        task_validator.save_task_specs(self.root, obs["run_id"], specs)
        diag["start_url"] = evidence["page"]["url"]
        diag["start_title"] = evidence["page"].get("title")
        diag["tasks"] = [_task_from_spec(s) for s in specs["task_specs"][:MAX_TASKS]]

    def observe(self, diag: dict, set_stage) -> None:
        """과제 세트로 다시 진단할 때(F3): 관찰만 한다. 과제·성공 기준은 세트에서 이미 정해져 있다(LLM 호출 없음)."""
        from . import browser_safety, observer, task_discovery

        set_stage("observe")
        obs = observer.run_observer(diag["url"], headless=self.headless, project_root=self.root,
                                    policy=browser_safety.default_policy(), audit_mode=diag.get("mode") or "basic")
        diag["observation_run_id"] = obs["run_id"]
        evidence = task_discovery.load_evidence(self.root / "data" / "runs" / obs["run_id"] / "evidence.json")
        diag["start_url"] = evidence["page"]["url"]
        diag["start_title"] = evidence["page"].get("title")

    def validate_user_tasks(self, diag: dict, tasks: list) -> dict:
        """고친·추가한 과제를 다시 검증하고 성공 기준을 만든다(AC-6). 결과는 진단 폴더에만 저장."""
        from . import task_discovery, task_validator

        evidence = task_discovery.load_evidence(self.root / "data" / "runs" / diag["observation_run_id"] / "evidence.json")
        candidates = [{"task_id": t["task_id"], "task": t["goal"], "source": "user",
                       "evidence_ids": t.get("evidence_ids") or [], "confidence": "medium"} for t in tasks]
        return task_validator.validate_tasks({"run_id": diag["observation_run_id"], "task_candidates": candidates},
                                             task_discovery.trim_evidence(evidence))

    def load_original_spec(self, diag: dict, task_id: str) -> dict | None:
        from . import task_validator

        return task_validator.load_task_spec(self.root, diag["observation_run_id"], task_id)

    def run_task(self, diag: dict, task: dict, spec: dict, path_run_id: str, on_step, set_phase) -> dict:
        from . import browser_safety, outcome_judge, path_executor, step_friction_analyzer

        task_info = {"task_method": "diagnosis", "task_id": task["task_id"], "task": task["goal"],
                     "start_url": diag.get("start_url") or diag["url"],
                     "source_observation_run_id": diag["observation_run_id"]}
        cond = diag.get("conditions")  # 과제 세트 버전의 실행 조건(F3). 없으면 기존 기본값
        extra = {}
        if cond:
            from . import task_sets

            extra = {"max_steps": task_sets.clean_conditions(cond)["max_steps"], "viewport": task_sets.viewport_size(cond)}
        pr = path_executor.execute_path(self.root, path_run_id, task_info, headless=self.headless,
                                        policy=browser_safety.default_policy(), on_step=on_step, **extra)
        set_phase("judge")
        judgement = outcome_judge.judge_and_classify(self.root, path_run_id, spec)
        verdict = judgement["judgement"]["verdict"]
        set_phase("analyze")
        friction = step_friction_analyzer.analyze_path_run(self.root, path_run_id, judge_verdict=verdict)
        step_friction_analyzer.save_friction_result(self.root, path_run_id, friction)
        return {"executor_status": pr["status"], "verdict": verdict, "steps": pr["total_steps"]}


def _task_from_spec(spec: dict) -> dict:
    warnings = spec["validation"].get("warnings") or []
    predicted_met = "likely_met_on_start_page" in warnings
    runnable = spec["status"] != "rejected"
    return {
        "task_id": spec["task_id"],
        "goal": spec["goal"],
        "original_goal": spec["goal"],
        "source": spec.get("source") or "discovery",
        "evidence_ids": [],
        "validation": {"status": spec["status"], "issues": spec["validation"].get("issues") or [], "warnings": warnings},
        "predicted_met_on_start": predicted_met,
        # 실행 가능하고, 시작 화면에서 이미 끝날 것으로 보이지 않는 과제만 기본으로 켠다(AC-11)
        "enabled": runnable and not predicted_met,
        "status": "pending" if runnable and not predicted_met else ("rejected" if not runnable else "off"),
    }


def create_for_task_set(store: "DiagnosisStore", ts: dict, version_no: int, change_note: str = "", workspace_id: str | None = None) -> dict:
    """과제 세트 버전으로 새 진단을 만든다(F3). 과제·성공 기준·조건을 세트에서 그대로 가져온다.
    change_note: 지난 측정 뒤 사이트에서 무엇을 바꿨는지(개선 전후 비교에 표시)."""
    from . import task_sets

    v = task_sets.version(ts, version_no)
    if not v:
        raise ValueError("과제 세트 버전을 찾을 수 없습니다.")
    tasks, specs = task_sets.tasks_for_run(ts, v)
    diag = store.create(ts["start_url"], workspace_id)

    def fill(d):
        d["task_set"] = {"set_id": ts["set_id"], "version": v["version"], "name": ts["name"]}
        d["conditions"] = task_sets.clean_conditions(v["conditions"])
        d["change_note"] = " ".join((change_note or "").split())[:200]
        d["tasks"] = tasks

    store.update(diag["diagnosis_id"], fill)
    store.save_specs(diag["diagnosis_id"], specs)
    return store.load(diag["diagnosis_id"])


# ---------------------------------------------------------------------------
# 작업 스레드
# ---------------------------------------------------------------------------


STAGE_TEXT = {"waiting": "실행 차례를 기다리는 중", "setup": "작업 환경을 준비하는 중(보통 1분 이내)", "observe": "사이트 첫 화면을 관찰하는 중", "discover": "사용자가 하려 할 과제를 찾는 중",
              "validate": "과제마다 성공 기준을 만드는 중"}
PHASE_TEXT = {"execute": "에이전트가 길을 찾는 중", "judge": "독립 판정자가 도착 화면을 확인하는 중",
              "analyze": "단계별 마찰 지표를 계산하는 중"}


class Worker:
    """진단 작업을 한 번에 하나씩 처리하는 daemon 스레드. 동시에 브라우저 하나만 띄운다."""

    def __init__(self, store: DiagnosisStore, engine: Engine):
        self.store = store
        self.engine = engine
        self.queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.pending_ids: list = []
        # 중단 요청(U7, D-040). 작업자가 진단 파일을 통째로 저장하므로 요청은 파일이 아니라 여기(같은 프로세스) 둔다
        self._cancel: set = set()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, name="diagnosis-worker", daemon=True)
            self._thread.start()

    def submit(self, kind: str, diagnosis_id: str) -> None:
        self.start()
        with self._lock:
            self.pending_ids.append(diagnosis_id)
        self.queue.put((kind, diagnosis_id))

    def request_cancel(self, diagnosis_id: str) -> None:
        """수행 중이면 지금 과제를 끝까지 기록한 뒤 멈추고, 대기 중이면 시작하지 않는다(과제 사이에서만 멈춘다)."""
        with self._lock:
            self._cancel.add(diagnosis_id)

    def cancel_requested(self, diagnosis_id: str) -> bool:
        with self._lock:
            return diagnosis_id in self._cancel

    def _clear_cancel(self, diagnosis_id: str) -> None:
        with self._lock:
            self._cancel.discard(diagnosis_id)

    def position(self, diagnosis_id: str) -> int:
        """대기열에서 앞에 있는 진단 수(0이면 지금 처리 중이거나 다음 차례)."""
        with self._lock:
            return self.pending_ids.index(diagnosis_id) if diagnosis_id in self.pending_ids else 0

    def join_idle(self, timeout: float) -> bool:
        """테스트용: 대기열이 빌 때까지 기다린다."""
        done = threading.Event()

        def waiter():
            self.queue.join()
            done.set()

        threading.Thread(target=waiter, daemon=True).start()
        return done.wait(timeout)

    def _loop(self) -> None:
        while True:
            kind, diagnosis_id = self.queue.get()
            try:
                if kind == "prepare":
                    self._prepare(diagnosis_id)
                elif kind == "run":
                    self._run(diagnosis_id)
            except Exception:  # noqa: BLE001 - 작업 하나의 예외가 스레드를 죽이지 않게
                detail = traceback.format_exc(limit=3)
                try:
                    self.store.update(diagnosis_id, lambda d: (_mark_interrupted(d, "worker_error"),
                                                               d.update(error_detail=detail[-800:])))
                except Exception:  # noqa: BLE001 - 상태 저장마저 실패해도 대기열은 계속 돈다
                    pass
            finally:
                with self._lock:
                    if diagnosis_id in self.pending_ids:
                        self.pending_ids.remove(diagnosis_id)
                self.queue.task_done()

    # --- 준비: 관찰 → 과제 찾기 → 검증 ---
    def _prepare(self, diagnosis_id: str) -> None:
        diag = self.store.load(diagnosis_id)
        if not diag or diag["status"] != "preparing":
            return

        def set_stage(stage):
            diag["stage"] = stage
            self.store.save(diag)

        from . import llm_client

        with llm_client.call_budget(diag["max_calls"]):
            start_calls = self.engine.calls_made()
            try:
                if diag.get("task_set") or diag.get("challenge_draft"):
                    # 과제·기준은 세트에서, 또는 챌린지 직접 만들기(CHALLENGE-02 §4)에서 사용자가 쓴 과제 하나로(과제 찾기 생략)
                    self.engine.observe(diag, set_stage)
                else:
                    self.engine.prepare(diag, set_stage)
            except Exception as e:  # noqa: BLE001
                diag["status"], diag["error"] = "failed", friendly_error(e)
                diag.update(failure_record(e))  # 원인 종류와 원인 기록(D-057). 기록은 화면에 보이지 않는다
                logging.getLogger("detour.diagnosis").warning("진단 준비 실패 %s [%s] %s", diagnosis_id,
                                                              diag["error_kind"], diag["error_detail"])
                diag["llm_calls"] = self.engine.calls_made() - start_calls
                self.store.save(diag)
                return
            diag["llm_calls"] = self.engine.calls_made() - start_calls
        diag["status"], diag["stage"] = "ready", None
        self.store.save(diag)

    # --- 실행: 켠 과제를 차례로 ---
    def _run(self, diagnosis_id: str) -> None:
        from . import llm_client

        diag = self.store.load(diagnosis_id)
        if not diag or diag["status"] != "queued":
            self._clear_cancel(diagnosis_id)
            return
        if self.cancel_requested(diagnosis_id):  # 차례가 오기 전에 멈춰 달라고 했다
            _mark_interrupted(diag, "user_cancel")
            self.store.save(diag)
            self._clear_cancel(diagnosis_id)
            return
        diag["status"] = "running"
        diag["started_at"] = diag.get("started_at") or _now()
        diag["run_started_at"] = _now()
        diag.pop("finished_at", None)
        diag.pop("interrupt_reason", None)
        diag.pop("error", None)
        self.store.save(diag)
        with llm_client.call_budget(max(0, diag["max_calls"] - diag["llm_calls"])):
            cancelled = self._run_tasks(diag)
        self._clear_cancel(diagnosis_id)
        if cancelled:
            return
        diag["status"] = "completed"
        diag["finished_at"] = _now()
        diag["active_seconds"] = _active_seconds(diag)
        diag.pop("run_started_at", None)
        self.store.save(diag)

    def _stop_if_cancelled(self, diag: dict) -> bool:
        if not self.cancel_requested(diag["diagnosis_id"]):
            return False
        _mark_interrupted(diag, "user_cancel")
        self.store.save(diag)
        return True

    def _run_tasks(self, diag: dict) -> bool:
        """과제를 차례로 수행한다. 사용자가 멈춰 달라고 했으면 과제 사이에서 멈추고 True를 돌려준다."""
        diagnosis_id = diag["diagnosis_id"]
        if self._stop_if_cancelled(diag):
            return True
        # 1) 고친·추가한 과제를 다시 검증(성공 기준을 고친 문장으로 새로 만든다). 이미 기준이 있으면 그대로 쓴다
        user_tasks = [t for t in diag["tasks"] if t["status"] == "queued" and
                      (t["source"] == "user" or t["goal"] != t["original_goal"])
                      and not self.store.load_spec(diagnosis_id, t["task_id"])]
        user_specs = {}
        if user_tasks:
            start = self.engine.calls_made()
            try:
                specs = self.engine.validate_user_tasks(diag, user_tasks)
            except Exception as e:  # noqa: BLE001
                from .llm_client import LLMBudgetError

                specs = {"task_specs": []}
                for t in user_tasks:
                    if isinstance(e, LLMBudgetError):
                        t["status"], t["error"] = "skipped_budget", friendly_error(e)
                    else:
                        t["status"], t["error"] = "error", "과제 검증 실패: " + friendly_error(e)
            diag["llm_calls"] += self.engine.calls_made() - start
            self.store.save_specs(diagnosis_id, specs)
            for s in specs.get("task_specs", []):
                user_specs[s["task_id"]] = s
                t = next(x for x in diag["tasks"] if x["task_id"] == s["task_id"])
                t["validation"] = {"status": s["status"], "issues": s["validation"]["issues"],
                                   "warnings": s["validation"]["warnings"]}
                if s["status"] == "rejected":
                    t["status"] = "rejected"
            self.store.save(diag)

        # 2) 과제 수행
        diag.pop("budget_exhausted", None)
        for task in diag["tasks"]:
            if task["status"] != "queued":
                continue
            if self._stop_if_cancelled(diag):
                return True
            if diag["llm_calls"] + PER_TASK_CALL_RESERVE > diag["max_calls"] or diag.get("budget_exhausted"):
                task["status"] = "skipped_budget"
                if diag.get("budget_exhausted"):
                    task["error"] = diag["budget_exhausted"]
                self.store.save(diag)
                continue
            spec = (user_specs.get(task["task_id"]) or self.store.load_spec(diagnosis_id, task["task_id"])
                    or self.engine.load_original_spec(diag, task["task_id"]))
            if not spec:
                task["status"], task["error"] = "error", "성공 기준을 찾을 수 없어 판정할 수 없습니다."
                self.store.save(diag)
                continue
            self._run_one(diag, task, spec)
        return False

    def _run_one(self, diag: dict, task: dict, spec: dict) -> None:
        from . import path_executor

        path_run_id = path_executor.make_path_run_id()
        task.update(status="running", path_run_id=path_run_id, started_at=_now(), phase="execute", phase_at=_now(), live=None, trail=[])
        self.store.save(diag)
        base_calls, start = diag["llm_calls"], self.engine.calls_made()

        def sync_calls():
            diag["llm_calls"] = base_calls + self.engine.calls_made() - start

        def on_step(step):
            task["live"] = {
                "step_no": step.get("step_no"),
                "title": step.get("title"),
                "label": _live_label(step),
                "effect": result_view.EFFECT_TEXT.get(step.get("action_effect") or "", ""),
            }
            trail = task.setdefault("trail", [])
            trail.append({"title": step.get("title"), "action": step.get("action"),
                          "label": _live_label(step), "effect": step.get("action_effect")})
            del trail[:-10]
            sync_calls()
            self.store.save(diag)

        def set_phase(phase):
            task["phase"] = phase
            task["phase_at"] = _now()  # D-108: 화면이 'N초째'를 보여 준다
            sync_calls()
            self.store.save(diag)

        try:
            outcome = self.engine.run_task(diag, task, spec, path_run_id, on_step, set_phase)
            task.update(status="done", **outcome)
        except Exception as e:  # noqa: BLE001 - 과제 하나의 실패가 진단 전체를 멈추지 않게(AC-7)
            from .llm_client import LLMBudgetError

            if isinstance(e, LLMBudgetError) or isinstance(e.__cause__, LLMBudgetError):
                budget_error = e if isinstance(e, LLMBudgetError) else e.__cause__
                task.update(status="skipped_budget", error=friendly_error(budget_error))
                diag["budget_exhausted"] = friendly_error(budget_error)
            else:
                task.update(status="error", error=friendly_error(e), error_detail=f"{type(e).__name__}: {str(e)[:300]}")
                logging.getLogger("detour.diagnosis").exception("과제 수행 실패: %s %s", diag["diagnosis_id"], task["task_id"])
        finally:
            sync_calls()
            task["finished_at"] = _now()
            task.pop("phase", None)
            task.pop("phase_at", None)
            self.store.save(diag)


def _active_seconds(diag: dict, until: str | None = None) -> int:
    """지금까지 실제로 수행한 시간(초). 수행 구간마다 더한다. until을 주면 그 시각까지만(재시작 복구용)."""
    total = int(diag.get("active_seconds") or 0)
    if diag.get("run_started_at"):
        end = datetime.fromisoformat(until) if until else datetime.now(timezone.utc)
        total += max(0, int((end - datetime.fromisoformat(diag["run_started_at"])).total_seconds()))
    return total


INTERRUPT_TEXT = {
    "restart": "서버가 다시 시작되어 수행 중이던 과제가 중단됐습니다.",
    "worker_error": ("작업 중 DETOUR AI 내부에서 예상하지 못한 오류로 멈췄습니다. 사이트나 AI 판단의 문제가 아니므로 "
                     "사이트의 사용성 문제로 판정하지 않았습니다. 남은 과제는 이어서 수행할 수 있습니다."),
    # 클라우드 실행(Vercel Sandbox) 쪽 원인. 사이트·AI 판단 실패가 아니라 DETOUR AI 실행 환경 문제다
    "job_lost": ("진단 작업 환경(클라우드)이 결과를 남기지 못하고 끝났습니다. DETOUR AI 쪽 문제이며 사이트의 사용성 문제로 "
                 "판정하지 않았습니다. 남은 과제는 이어서 수행할 수 있습니다."),
    "launch_failed": ("진단 작업 환경(클라우드)을 시작하지 못해 과제를 수행하지 않았습니다. DETOUR AI 쪽 문제이니 "
                      "잠시 뒤 이어서 수행해 주세요."),
    "user_cancel": "수행을 멈춰 달라는 요청으로 멈췄습니다. 남은 과제는 수행하지 않았습니다.",
    "setup_slow": ("진단 작업 환경(클라우드)을 준비하는 데 너무 오래 걸려 멈췄습니다. DETOUR AI 쪽 문제이며 사이트의 사용성 문제로 "
                   "판정하지 않았습니다. 잠시 뒤 이어서 수행해 주세요."),
}


def _mark_interrupted(d: dict, reason: str) -> None:
    """진행 중이던 진단을 멈춤 상태로: 대기·수행 중 과제는 '중단됨', 준비 중이면 실패. 원인을 남긴다."""
    if d["status"] == "preparing":
        d["status"] = "failed"
        d["error"] = ("준비 중에 서버가 다시 시작되어 중단됐습니다. 새로 진단해 주세요." if reason == "restart"
                      else "준비 중 예상하지 못한 오류로 멈췄습니다. 새로 진단해 주세요.")
    else:
        d["status"] = "interrupted"
        d["interrupt_reason"] = reason
        if d.get("run_started_at"):
            # 서버가 꺼져 있던 시간을 수행 시간에 넣지 않도록 마지막 저장 시각까지만 센다
            d["active_seconds"] = _active_seconds(d, until=d.get("updated_at") if reason == "restart" else None)
            d.pop("run_started_at", None)
    for t in d["tasks"]:
        if t["status"] in ("queued", "running"):
            t["status"] = "interrupted"
            t.pop("live", None)
            t.pop("phase", None)


def _live_label(step: dict) -> str:
    action = step.get("action")
    if action == "click":
        return f"{result_view.element_ref(step.get('element_text'))} 클릭"
    if action == "finish_success":
        return "목표를 이룰 수 있다고 판단"
    if action == "finish_failure":
        return "더 갈 곳이 없다고 판단"
    if action in result_view.NAV_LABEL:
        return result_view.NAV_LABEL[action]
    return "다음 행동을 고르는 중"


_HTTP_STATUS_RE = re.compile(r"HTTP (\d{3})\b")
_NET_ERR_RE = re.compile(r"net::(ERR_[A-Z0-9_]+)")
# 사이트에 접속하지 못한 원인(D-057). 관찰 엔진의 오류 문장·원인 예외를 읽어 나눈다(엔진은 바꾸지 않는다).
# 사이트에 들어가지 못한 경우는 사이트의 사용성 문제로 판정하지 않는다 — 진단이 시작되지 않은 것이다.
FAILURE_LABELS = {
    "site_blocked": "사이트 접근 차단", "http_error": "사이트 오류 응답", "timeout": "페이지 로딩 시간 초과",
    "network": "일시적 네트워크 오류", "browser": "브라우저 실행 오류", "analysis": "화면 분석 실패",
    "policy": "진단할 수 없는 주소", "service": "DETOUR AI 오류", "unknown": "원인 미확인",
}
_NOT_JUDGED = " 사이트에 들어가지 못한 것이므로 사이트의 사용성 문제로 판정하지 않았습니다."


def classify_access_failure(e: Exception) -> tuple[str, str] | None:
    """관찰·수행 중 사이트 접근 오류면 (종류, 안내 문장). 해당하지 않으면 None.
    안내 문장에는 내부 경로·서버 정보·원본 오류를 넣지 않는다(HTTP 상태 번호만)."""
    name, text = type(e).__name__, str(e)
    cause = e.__cause__
    module = type(e).__module__ or ""
    if name not in ("ObserverError", "PathExecutorError") and not module.startswith("playwright"):
        return None
    if "Chromium 실행에 실패" in text:
        return "browser", "진단용 브라우저를 실행하지 못했습니다. DETOUR AI 쪽 문제이니 잠시 뒤 다시 시도해 주세요."
    if "결과 저장에 실패" in text:
        return "service", "진단 결과를 저장하지 못했습니다. DETOUR AI 쪽 문제이니 잠시 뒤 다시 시도해 주세요."
    if "자동화 차단" in text:
        return "site_blocked", ("사이트가 자동화된 브라우저의 접속을 막는 화면을 보였습니다. 다시 시도해도 진단할 수 없을 가능성이 큽니다."
                                + _NOT_JUDGED)
    if "정책상 허용되지 않습니다" in text:
        return "policy", "주소를 연 뒤 진단할 수 없는 주소(내부망 등)로 이동해 멈췄습니다. 공개 인터넷 주소만 분석할 수 있습니다."
    m = _HTTP_STATUS_RE.search(text)
    if m:
        code = int(m.group(1))
        if code in (401, 403):
            return "site_blocked", (f"사이트가 접속을 거부했습니다(HTTP {code}). 자동화된 브라우저나 해외 서버의 접속을 막는 사이트일 수 있어, "
                                    "다시 시도해도 진단할 수 없을 가능성이 큽니다." + _NOT_JUDGED)
        if code == 429:
            return "site_blocked", f"사이트가 짧은 시간의 접속을 제한했습니다(HTTP 429). 잠시 뒤 다시 시도해 주세요." + _NOT_JUDGED
        if code in (404, 410):
            return "http_error", f"페이지를 찾을 수 없습니다(HTTP {code}). 주소를 확인해 주세요."
        if code >= 500:
            return "http_error", f"사이트 서버가 오류를 돌려주었습니다(HTTP {code}). 사이트 쪽의 일시적인 문제일 수 있으니 잠시 뒤 다시 시도해 주세요." + _NOT_JUDGED
        return "http_error", f"사이트가 요청을 처리하지 않았습니다(HTTP {code})." + _NOT_JUDGED
    if "navigation timeout" in text or type(cause).__name__ == "TimeoutError" or name == "TimeoutError":
        return "timeout", ("사이트가 30초 안에 열리지 않았습니다(페이지 로딩 시간 초과). 사이트가 느리거나 자동 접속에 응답하지 않을 수 있습니다. "
                           "잠시 뒤 다시 시도해 주세요." + _NOT_JUDGED)
    m = _NET_ERR_RE.search(text)
    if m:
        err = m.group(1)
        if err == "ERR_BLOCKED_BY_CLIENT":
            return "policy", "진단할 수 없는 주소로 이동하려 해 멈췄습니다. 공개 인터넷 주소만 분석할 수 있습니다."
        if err == "ERR_NAME_NOT_RESOLVED":
            return "network", "주소의 도메인을 찾을 수 없습니다. 주소에 오타가 없는지 확인해 주세요."
        if err.startswith("ERR_CERT") or "SSL" in err:
            return "network", "사이트의 보안 인증서에 문제가 있어 열지 않았습니다." + _NOT_JUDGED
        return "network", "사이트와 연결이 끊기거나 거부됐습니다(일시적 네트워크 오류일 수 있음). 잠시 뒤 다시 시도해 주세요." + _NOT_JUDGED
    if module.startswith("playwright") or "Execution context was destroyed" in text:
        return "analysis", "사이트는 열렸지만 화면을 읽지 못했습니다(화면 분석 실패). 화면이 계속 바뀌는 사이트일 수 있으니 잠시 뒤 다시 시도해 주세요."
    return "unknown", "사이트에 접속하거나 화면을 읽지 못했습니다. 사이트가 자동 접속을 막았거나 일시적으로 응답하지 않을 수 있습니다."


def failure_record(e: Exception) -> dict:
    """실패한 진단에 남길 값: 종류·표시 이름(화면용)과 원인 기록(운영 확인용, 화면에 보이지 않음)."""
    found = classify_access_failure(e)
    kind = found[0] if found else ("policy" if type(e).__name__ == "UnsafeUrlError" else
                                   "unknown" if type(e).__name__ not in ("LLMClientError", "TaskDiscoveryError") else "service")
    detail = f"{type(e).__name__}: {str(e)[:300]}"
    if e.__cause__ is not None:
        detail += f" | cause {type(e.__cause__).__name__}: {str(e.__cause__)[:200]}"
    # 다시 해도 결과가 같은 경우(접속 거부·없는 페이지·허용하지 않는 주소)는 다시 진단을 권하지 않는다
    m = _HTTP_STATUS_RE.search(str(e))
    retry = not (kind == "policy" or bool(m and m.group(1) in ("401", "403", "404", "410")))
    return {"error_kind": kind, "error_label": FAILURE_LABELS[kind], "error_detail": detail, "error_retry": retry}


def friendly_error(e: Exception) -> str:
    """사용자에게 보여 줄 한 문장. LLM 오류는 이미 원인이 보이는 한국어 문장이다(llm_client)."""
    name = type(e).__name__
    from .llm_client import LLMClientError

    if isinstance(e, LLMClientError):
        return str(e).split("\n")[0][:200]
    found = classify_access_failure(e)
    if found:
        return found[1]
    if name == "TaskDiscoveryError":
        return "과제 후보를 만들지 못했습니다. 잠시 후 다시 시도해 주세요."
    if name == "UnsafeUrlError":
        return "공개 인터넷 주소만 분석할 수 있습니다."
    return "예상하지 못한 오류로 중단됐습니다."


# ---------------------------------------------------------------------------
# 과제 검토 화면에서 보낸 값 반영
# ---------------------------------------------------------------------------


class ReviewError(ValueError):
    pass


def apply_task_review(diag: dict, form: dict) -> None:
    """form: {"enabled": set(task_id), "goal": {task_id: str}, "new_goals": [str]}.
    켜진 과제를 queued로, 꺼진 과제를 off로. 고친 문장과 새 과제를 반영한다."""
    if diag["status"] != "ready":
        raise ReviewError("이미 시작했거나 준비가 끝나지 않은 진단입니다.")
    enabled = set(form.get("enabled") or [])
    goals = form.get("goal") or {}
    for t in diag["tasks"]:
        new_goal = " ".join(str(goals.get(t["task_id"], t["goal"])).split())[:MAX_GOAL_CHARS]
        if t["status"] == "rejected" and t["source"] != "user":
            # 검증에서 빠진 과제(D-090): 문장을 고쳐 켜면 실행할 때 고친 문장으로 다시 검증한다(_run_tasks 1단계).
            # 그대로 켜면 같은 이유로 또 빠지므로 받지 않는다
            if t["task_id"] not in enabled:
                continue
            if not new_goal or new_goal == t["original_goal"]:
                raise ReviewError(f"‘{t['original_goal']}’은(는) 이대로는 수행할 수 없습니다. 문장을 고쳐야 다시 검증합니다.")
            t["goal"], t["status"], t["enabled"], t["rewritten"] = new_goal, "queued", True, True
            continue
        if new_goal:
            t["goal"] = new_goal
        t["status"] = "queued" if t["task_id"] in enabled else "off"
        t["enabled"] = t["task_id"] in enabled
    used = {t["task_id"] for t in diag["tasks"]}
    n = 1
    for goal in form.get("new_goals") or []:
        goal = " ".join(str(goal).split())[:MAX_GOAL_CHARS]
        if not goal:
            continue
        while f"U-{n:03d}" in used:
            n += 1
        task_id = f"U-{n:03d}"
        used.add(task_id)
        diag["tasks"].append({"task_id": task_id, "goal": goal, "original_goal": goal, "source": "user",
                              "evidence_ids": [], "validation": {"status": "unvalidated", "issues": [], "warnings": []},
                              "predicted_met_on_start": False, "enabled": True, "status": "queued"})
    queued = [t for t in diag["tasks"] if t["status"] == "queued"]
    if not queued:
        raise ReviewError("수행할 과제를 하나 이상 켜 주세요.")
    if len(queued) > MAX_TASKS:
        raise ReviewError(f"한 번에 최대 {MAX_TASKS}개까지 수행할 수 있습니다. 과제를 줄여 주세요.")
    diag["status"] = "queued"


RETRYABLE = ("interrupted", "pending", "queued", "running", "skipped_budget", "error")


def retryable_tasks(diag: dict) -> list:
    return [t for t in diag["tasks"] if t["status"] in RETRYABLE and t.get("enabled", True)]


def resume(diag: dict) -> None:
    """중단된 진단의 남은 과제, 또는 완료된 진단의 오류·건너뛴 과제를 다시 대기열에 넣는다(끝난 과제는 그대로).
    사용자가 고른 추가 수행이므로 이번 수행에 호출 상한만큼을 더 허용하고 그 사실을 기록한다."""
    if diag["status"] not in ("interrupted", "completed"):
        raise ReviewError("멈췄거나 끝난 진단만 다시 수행할 수 있습니다.")
    left = retryable_tasks(diag)
    if not left:
        raise ReviewError("다시 수행할 과제가 없습니다.")
    for t in left:
        t["status"] = "queued"
        for key in ("live", "phase", "error", "trail", "started_at", "finished_at", "error_detail"):
            t.pop(key, None)
    diag.pop("finished_at", None)
    diag["max_calls"] = diag["llm_calls"] + max_calls()
    diag["retries"] = int(diag.get("retries") or 0) + 1
    diag["status"] = "queued"


# ---------------------------------------------------------------------------
# 사람 검수(B-06 → F2) — 원 판정 파일은 바꾸지 않는다(D-021). 여러 검수·최종 판단은 src/reviews.py(덧붙이기 기록, D-029)
# ---------------------------------------------------------------------------

REVIEW_CHOICES = reviews.REVIEW_CHOICES


def review_path(project_root: Path, path_run_id: str) -> Path:
    """예전 형식(실행당 1건) 파일 위치. 새 검수는 여기에 쓰지 않는다(읽기만 — reviews._legacy)."""
    return Path(project_root) / "data" / "human_reviews" / f"{path_run_id}.json"


def load_review(project_root: Path, path_run_id: str | None) -> dict | None:
    """리포트·목록이 쓰는 검수 요약. choice는 사람 쪽 결론(최종 판단 > 일치한 의견), 의견이 갈리면 None."""
    if not path_run_id:
        return None
    try:
        s = reviews.summary(project_root, path_run_id)
    except reviews.ReviewError:
        return None
    if s["status"] == "none":
        return None
    last = (s["opinions"] or [{}])[-1]
    return {"choice": s["effective_choice"], "reason": last.get("reason", ""), "status": s["status"],
            "text": reviews.summary_text(s), "count": len(s["reviews"])}


def save_review(project_root: Path, path_run_id: str, choice: str, reason: str, judge_verdict: str | None,
                reviewer: str = "", evidence: list | None = None) -> dict:
    """검수 1건을 덧붙인다(이전 검수를 덮지 않는다)."""
    try:
        return reviews.add_review(project_root, path_run_id, choice, reason, reviewer=reviewer, evidence=evidence,
                                  judge_verdict=judge_verdict)
    except reviews.ReviewError as e:
        raise ReviewError(str(e)) from e


# ---------------------------------------------------------------------------
# 사이트 리포트
# ---------------------------------------------------------------------------

TASK_STATUS_TEXT = {"pending": "대기", "off": "끔", "queued": "대기", "running": "수행 중", "done": "완료",
                    "error": "오류", "rejected": "AI가 수행할 수 없는 과제", "skipped_budget": "비용 상한으로 건너뜀",
                    "interrupted": "중단됨"}
BASIS_ORDER = {"measured": 0, "estimated": 1, "method": 2}
NOT_A_PROBLEM = ("이번 실행에서는 눈에 띄는 걸림돌이 없었습니다", "추가로 측정된 걸림돌은 없습니다")


def task_outcome(project_root: Path, task: dict) -> dict:
    """완료된 과제 하나의 판정·발견 요약(저장 파일 기준, 결과 화면과 같은 함수 사용)."""
    run = result_view.load_run(Path(project_root), task.get("path_run_id") or "")
    if not run:
        return {"kind": "missing"}
    view = result_view.build_result_view(run, lambda f: f)
    v = view["verdict"]
    if v.get("needs_recheck"):
        kind = "recheck"  # D-110: 충족 판정이지만 수행이 오류로 중단됨
    elif not v["navigation_required"]:
        kind = "no_navigation"
    else:
        kind = {"SUCCESS": "reached", "FAILURE": "not_reached", "BLOCKED": "blocked"}.get(v["code"], "undetermined")
    return {"kind": kind, "verdict": v, "findings": view["findings"], "behavior": view["behavior"],
            "journey": view["journey"], "arrival": view["arrival"],
            "review": load_review(project_root, task.get("path_run_id"))}


KIND_TEXT = {"reached": "목표 도달", "not_reached": "도달하지 못함", "blocked": "로그인·안전 정책으로 중단",
             "no_navigation": "시작 페이지에서 끝남", "undetermined": "판정 불가", "missing": "기록 없음",
             "error": "오류", "skipped": "비용 상한으로 건너뜀", "interrupted": "중단됨", "rejected": "AI가 수행할 수 없는 과제",
             "recheck": "재확인 필요"}
JUDGED_KINDS = ("reached", "not_reached", "blocked", "no_navigation", "undetermined", "recheck")
# 리포트 상단 집계(D-104): 저장된 독립 판정 결과로만 센다. '시작 페이지'는 첫 화면에 보였다는 뜻이 아니라, 시작한 페이지의 글자
# (판정자는 페이지 전체 글자를 본다)에서 기준을 확인했다는 뜻이다. 클릭 0회라도 판정이 SUCCESS가 아니면 충족으로 세지 않는다.
SUMMARY_TEXT = {"met_after_move": "다른 페이지에서 충족", "met_on_start": "시작 페이지에서 충족", "not_reached": "미충족",
                "blocked": "로그인·안전 정책으로 멈춤", "recheck": "재확인 필요", "start_unjudged": "시작 페이지에서 끝남(판정 없음)",
                "undetermined": "성공 여부를 판단하지 못함", "missing": "기록 없음", "error": "수행 중 오류",
                "skipped": "비용 상한으로 건너뜀", "interrupted": "중단됨", "rejected": "AI가 수행할 수 없는 과제"}
SUMMARY_BAR = {"met_after_move": "ok", "met_on_start": "ok", "not_reached": "no", "blocked": "hold", "recheck": "hold"}  # 나머지는 회색(판단·수행 안 됨)
MET_BUCKETS = ("met_after_move", "met_on_start")


MERGE_CODES = ("popup_overlay",)  # D-110: 사이트 전체에 걸린 같은 발견(첫 화면 팝업 등)은 과제마다 따로 쓰지 않는다


def merge_same_findings(issues: list) -> list:
    """같은 종류·같은 제목의 발견이 여러 과제에서 나오면 하나로 합치고 '과제 N개에서'를 붙인다."""
    out, groups = [], {}
    for f in issues:
        if f.get("code") in MERGE_CODES:
            key = (f.get("code"), f.get("title"))
            if key in groups:
                groups[key].append(f)
                continue
            groups[key] = [f]
        out.append(f)
    for group in groups.values():
        if len(group) > 1:
            first, tasks = group[0], list(dict.fromkeys(g["task_id"] for g in group))
            first["evidence"] = f"과제 {len(tasks)}개에서 같은 팝업이 보였습니다. " + first["evidence"]
            first["goal"] = ", ".join(dict.fromkeys(g["goal"] for g in group))
            first["task_ids"] = tasks
    return out


def outcome_bucket(kind: str, verdict_code: str | None = None, moved: bool = True) -> str:
    """과제 결과 → 상단 집계 칸. 충족 여부는 판정 코드(SUCCESS)로만 정한다.
    D-110: '다른 페이지에서 충족'은 주소·페이지가 실제로 바뀌었을 때만. 같은 페이지에서 끝났으면 '시작 페이지에서 충족'."""
    if kind == "reached":
        return "met_after_move" if moved else "met_on_start"
    if kind == "no_navigation":
        return "met_on_start" if verdict_code == "SUCCESS" else "start_unjudged"
    return kind


def report_summary(buckets: dict) -> dict:
    """상단 문구·숫자·막대·칩·화면 낭독기 설명이 함께 쓰는 집계 하나(D-104)."""
    total = sum(buckets.values())
    met = sum(buckets.get(k, 0) for k in MET_BUCKETS)
    chips = [{"key": k, "label": SUMMARY_TEXT[k], "n": buckets[k], "tone": SUMMARY_BAR.get(k, "mute")}
             for k in SUMMARY_TEXT if buckets.get(k)]
    bar = {tone: sum(c["n"] for c in chips if c["tone"] == tone) for tone in ("ok", "no", "hold", "mute")}
    detail = ", ".join(f"{c['label']} {c['n']}개" for c in chips)
    aria = f"과제 {total}개 중 성공 기준 충족 {met}개" + (f". {detail}" if detail else "")
    return {"total": total, "met": met, "chips": chips, "bar": bar, "aria": aria}
STATUS_KIND = {"error": "error", "skipped_budget": "skipped", "interrupted": "interrupted", "running": "interrupted",
               "queued": "interrupted", "pending": "interrupted"}


def _dedup_notes(notes: list) -> list:
    seen, out = set(), []
    for f in notes:
        key = (f["title"], f["task_id"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out[:6]


def build_report(project_root: Path, diag: dict) -> dict:
    rows, issues, run_notes = [], [], []
    counts = {k: 0 for k in KIND_TEXT}
    buckets = {k: 0 for k in SUMMARY_TEXT}
    reviewed = agreed = disagreed = 0
    for t in diag["tasks"]:
        row = {"task": t, "status_text": TASK_STATUS_TEXT.get(t["status"], t["status"]), "outcome": None}
        if t["status"] in STATUS_KIND and t.get("enabled", True):
            counts[STATUS_KIND[t["status"]]] += 1
            buckets[STATUS_KIND[t["status"]]] += 1
        elif t["status"] == "rejected" and t.get("enabled"):
            counts["rejected"] += 1  # 사용자가 켰는데 수행 직전 검증에서 빠진 과제
            buckets["rejected"] += 1
        if t["status"] == "done":
            out = task_outcome(project_root, t)
            row["outcome"] = out
            bucket = outcome_bucket(out["kind"], (out.get("verdict") or {}).get("code"), (out.get("verdict") or {}).get("moved", True))
            row["kind_text"] = SUMMARY_TEXT[bucket]
            row["bucket"] = bucket
            counts[out["kind"]] += 1
            buckets[bucket] += 1
            if out.get("review"):
                reviewed += 1
                agreed += out["review"]["choice"] == "agree"
                disagreed += out["review"]["choice"] == "disagree"
            for f in out.get("findings") or []:
                if f["title"] in NOT_A_PROBLEM:
                    continue
                item = {**f, "task_id": t["task_id"], "goal": t["goal"]}
                # '먼저 볼 문제'에는 사이트 후보만(D-064). 에이전트·자동화·과제 정의 기록은 따로 모아 사이트 문제와 섞지 않는다
                (issues if f.get("origin", "site") == "site" else run_notes).append(item)
        rows.append(row)

    issues = merge_same_findings(issues)
    seen, top = set(), []
    for f in sorted(issues, key=lambda f: (BASIS_ORDER.get(f["basis"], 9), f["task_id"])):
        key = (f["title"], f["task_id"])
        if key in seen:
            continue
        seen.add(key)
        top.append(f)
    judged = sum(counts[k] for k in JUDGED_KINDS)
    summary = report_summary(buckets)
    return {
        "rows": rows,
        "counts": counts,
        "summary": summary,
        "judged": judged,
        "attempted": sum(1 for t in diag["tasks"] if t["status"] in ("done", "error")),
        "headline": _headline(counts, judged, diag, summary),
        "total": sum(counts.values()),
        "retryable": len(retryable_tasks(diag)),
        "top_issues": top[:3],
        "run_notes": _dedup_notes(run_notes),
        "more_issues": max(0, len(top) - 3),
        "reviewed": reviewed,
        "agreed": agreed,
        "disagreed": disagreed,
        "errors": [r for r in rows if r["task"]["status"] == "error"],
        "skipped": [r for r in rows if r["task"]["status"] in ("skipped_budget", "interrupted")],
    }


def _headline(counts: dict, judged: int, diag: dict, summary: dict | None = None) -> str:
    """결론 한 줄. 분모는 사용자가 수행하기로 고른 과제 전부(오류·건너뜀·중단 포함) — 일부만 수행하고
    '전부 도달'처럼 보이지 않게 한다(R1 독립 검토). 분자는 독립 판정이 성공 기준 충족으로 본 과제(이동 후 + 시작 페이지, D-104).
    분류별 수는 바로 아래 칩이 같은 집계로 보여 준다."""
    total = sum(counts.values())
    if total == 0:
        return "수행한 과제가 없습니다."
    if judged == 0:
        return f"과제 {total}개 중 판정까지 끝난 과제가 없습니다"
    met = summary["met"] if summary else counts["reached"]
    return f"과제 {total}개 중 {met}개가 성공 기준을 충족했습니다"


def home_summary(project_root: Path, diag: dict) -> dict:
    """홈 목록 한 줄 요약(파일을 많이 읽지 않도록 완료된 진단만 리포트를 계산)."""
    if diag["status"] in ("completed", "interrupted"):
        report = build_report(project_root, diag)
        return {"headline": report["headline"], "top_issue": report["top_issues"][0]["title"] if report["top_issues"] else None}
    return {"headline": None, "top_issue": None}


def find_by_path_run(store: "DiagnosisStore", path_run_id: str) -> dict | None:
    """과제 실행 기록이 속한 진단(과제 기록 화면에서 진단 리포트로 돌아가는 길)."""
    for diag in store.list(limit=200):
        for t in diag["tasks"]:
            if t.get("path_run_id") == path_run_id:
                return {"diagnosis_id": diag["diagnosis_id"], "site": diag["site"], "task_id": t["task_id"],
                        "task_done": t["status"] == "done"}
    return None


def review_agreement(project_root: Path) -> dict:
    """전체 검수 집계: 판정 일치율(PRODUCT_STRATEGY 품질 지표). 실행마다 사람 쪽 결론 하나로 센다(최종 판단 > 일치한 의견).
    판단 보류는 분모에서 빼고, 검수자 의견이 갈린 실행은 따로 센다."""
    agree = disagree = unsure = split = 0
    for run_id in reviews.all_run_ids(project_root):
        s = reviews.summary(project_root, run_id)
        if s["status"] == "split":
            split += 1
            continue
        c = s["effective_choice"]
        agree += c == "agree"
        disagree += c == "disagree"
        unsure += c == "unsure"
    decided = agree + disagree
    return {"agree": agree, "disagree": disagree, "unsure": unsure, "split": split,
            "rate": round(100 * agree / decided) if decided else None}


# ---------------------------------------------------------------------------
# 프로세스 단위 싱글턴(웹 앱이 쓴다)
# ---------------------------------------------------------------------------

_singleton: dict = {}
_singleton_lock = threading.Lock()


def runtime(project_root: Path) -> tuple:
    """(store, worker). 프로젝트 경로마다 하나. 처음 만들 때 중단된 진단을 정리한다."""
    key = str(Path(project_root).resolve())
    with _singleton_lock:
        if key not in _singleton:
            from . import cloud_store

            if cloud_store.enabled():  # Vercel: 작업은 Sandbox에서(cloud_runner). 이 프로세스가 맡은 작업이 없으니 복구도 없다
                from . import cloud_runner

                _singleton[key] = cloud_runner.make_runtime(project_root)
                return _singleton[key]
            store = DiagnosisStore(project_root)
            store.recover_interrupted()
            _singleton[key] = (store, Worker(store, Engine(project_root)))
        return _singleton[key]
