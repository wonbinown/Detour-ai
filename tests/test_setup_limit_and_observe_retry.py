"""D-069: 작업 환경 준비(설치) 2분 제한과 관찰 중 페이지 이동 재시도. LLM·네트워크·실제 Sandbox 없음."""
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from playwright.sync_api import Error as PlaywrightError

from src import cloud_job, cloud_runner, diagnosis, observer

pytestmark = pytest.mark.unit
H = cloud_runner.SBX_HOME


class FakeFs:
    def __init__(self, files: dict):
        self.files = files

    def exists(self, path):
        return path in self.files

    def read_text(self, path):
        return self.files[path]


class FakeSb:
    def __init__(self, files):
        self.fs, self.stopped = FakeFs(files), False

    def stop(self):
        self.stopped = True


def ago(seconds):
    return datetime.now(timezone.utc) - timedelta(seconds=seconds)


class SetupLimitTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="d069_"))
        self.store = cloud_runner.CloudStore(self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_job_script_marks_setup_start_and_end(self):
        script = cloud_runner.JOB_SH
        self.assertLess(script.index('setup_started'), script.index('if [ ! -x "$V/bin/python" ]'))
        self.assertLess(script.index("playwright install chromium"), script.index("setup_done"))
        self.assertLess(script.index("setup_done"), script.index("src.cloud_job"))

    def test_slow_setup_is_detected_from_the_start_mark_or_the_launch_time(self):
        job = {"sandbox": "sb1", "started_at": ago(30).isoformat()}
        slow = int(time.time()) - cloud_runner.SETUP_LIMIT - 5
        self.assertTrue(cloud_runner.CloudStore._setup_too_slow(FakeFs({f"{H}/setup_started": str(slow)}), job))
        ok = int(time.time()) - 40
        self.assertFalse(cloud_runner.CloudStore._setup_too_slow(FakeFs({f"{H}/setup_started": str(ok)}), job))
        self.assertFalse(cloud_runner.CloudStore._setup_too_slow(
            FakeFs({f"{H}/setup_started": str(slow), f"{H}/setup_done": "1"}), job))  # 끝났으면 늦어도 멈추지 않는다
        # 명령이 시작조차 못 했으면(시작 기록 없음) 배정 시각부터 센다
        self.assertFalse(cloud_runner.CloudStore._setup_too_slow(FakeFs({}), job))
        late = {"sandbox": "sb1", "started_at": ago(cloud_runner.SETUP_LIMIT + 10).isoformat()}
        self.assertTrue(cloud_runner.CloudStore._setup_too_slow(FakeFs({}), late))

    def test_slow_setup_stops_the_sandbox_and_fails_preparation_with_a_reason(self):
        d = diagnosis.DiagnosisStore.create(self.store, "https://example.com/")
        job = {"sandbox": "sb1", "started_at": ago(300).isoformat(), "kind": "prepare"}
        diagnosis.DiagnosisStore.update(self.store, d["diagnosis_id"], lambda x: x.update(
            status="preparing", stage="setup", cloud_job=job, job={"kind": "prepare", "seq": 1, "state": "assigned"}))
        sb = FakeSb({f"{H}/setup_started": str(int(time.time()) - 300)})
        with patch.object(cloud_runner.CloudStore, "load", diagnosis.DiagnosisStore.load), \
                patch.object(cloud_runner, "release") as release:
            fresh = self.store._stop_slow_setup(d["diagnosis_id"], sb, job)
        self.assertTrue(sb.stopped)
        self.assertEqual(fresh["status"], "failed")
        self.assertEqual(fresh["error"], cloud_runner.SETUP_SLOW_ERROR)
        self.assertEqual((fresh["error_kind"], fresh["error_detail"]), ("service", "setup_slow"))
        self.assertEqual(fresh["job"]["state"], "failed")
        self.assertTrue(cloud_runner.no_result(fresh))  # 결과가 없으니 이용 횟수에서 뺀다(D-058)
        release.assert_called_once()

    def test_slow_setup_during_a_run_interrupts_with_its_own_reason(self):
        d = diagnosis.DiagnosisStore.create(self.store, "https://example.com/")
        job = {"sandbox": "sb2", "started_at": ago(300).isoformat(), "kind": "run"}
        diagnosis.DiagnosisStore.update(self.store, d["diagnosis_id"], lambda x: x.update(
            status="running", cloud_job=job, tasks=[{"task_id": "T-001", "status": "queued", "goal": "g"}]))
        with patch.object(cloud_runner.CloudStore, "load", diagnosis.DiagnosisStore.load), patch.object(cloud_runner, "release"):
            fresh = self.store._stop_slow_setup(d["diagnosis_id"], FakeSb({}), job)
        self.assertEqual((fresh["status"], fresh["interrupt_reason"]), ("interrupted", "setup_slow"))
        self.assertIn("setup_slow", diagnosis.INTERRUPT_TEXT)

    def test_setup_seconds_are_recorded_for_speed_measurement(self):
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://example.com/")
        (self.root / "setup_started").write_text("1000")
        (self.root / "setup_done").write_text("1041")
        self.assertEqual(cloud_job.record_setup_seconds(store, d["diagnosis_id"], self.root), 41)
        self.assertEqual(store.load(d["diagnosis_id"])["timings"]["setup_s"], 41)
        (self.root / "setup_done").unlink()
        self.assertIsNone(cloud_job.record_setup_seconds(store, d["diagnosis_id"], self.root))  # 기록이 없으면 그대로


class FakePage:
    """첫 evaluate에서 '페이지 이동으로 실행 문맥이 사라짐'을 낸 뒤, 새 페이지에서는 정상으로 읽힌다."""

    def __init__(self, fail_times=1, message="Page.evaluate: Execution context was destroyed, most likely because of a navigation"):
        self.calls, self.fail_times, self.message, self.url, self.waited = 0, fail_times, message, "https://www.gov.kr/", []

    def evaluate(self, js):
        self.calls += 1
        if self.calls <= self.fail_times:
            self.url = "https://www.gov.kr/portal/main"
            raise PlaywrightError(self.message)
        return [{"js": len(js)}]

    def title(self):
        return "정부24"

    def wait_for_load_state(self, state, timeout=None):
        self.waited.append(state)

    def wait_for_timeout(self, ms):
        self.waited.append(ms)


class ObserveRetryTest(unittest.TestCase):
    def test_navigation_during_reading_is_retried_once_and_recorded(self):
        page = FakePage()
        elements, content, title, moved = observer.extract_with_retry(page)
        self.assertEqual((title, moved), ("정부24", "https://www.gov.kr/"))
        self.assertIn("load", page.waited)  # 새 페이지가 뜨기를 기다린 뒤 다시 읽는다
        self.assertTrue(elements and content)

    def test_second_failure_and_other_errors_are_not_hidden(self):
        with self.assertRaises(PlaywrightError):
            observer.extract_with_retry(FakePage(fail_times=5))  # 두 번째도 실패하면 그대로 실패
        with self.assertRaises(PlaywrightError):
            observer.extract_with_retry(FakePage(message="Target crashed"))  # 이동이 아닌 오류는 다시 시도하지 않는다

    def test_no_navigation_reads_once(self):
        page = FakePage(fail_times=0)
        *_, moved = observer.extract_with_retry(page)
        self.assertIsNone(moved)
        self.assertEqual(page.calls, 2)
