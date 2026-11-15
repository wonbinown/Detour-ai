"""D-057 진단 준비 실패 원인 분류. 관찰 엔진이 실제로 내는 오류 문장(인프런 HTTP 403 재현 포함)으로 확인한다.
브라우저·LLM을 쓰지 않는다."""
import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from src import diagnosis
from src.observer import ObserverError

pytestmark = pytest.mark.unit


def _obs(msg, cause=None):
    e = ObserverError(msg)
    e.__cause__ = cause
    return e


CASES = [
    # (오류, 종류, 다시 진단 권함, 안내에 들어갈 말)
    (_obs("페이지가 오류 상태를 반환했습니다: HTTP 403 https://www.inflearn.com/"), "site_blocked", False, "HTTP 403"),
    (_obs("페이지가 오류 상태를 반환했습니다: HTTP 429 https://a.example/"), "site_blocked", True, "HTTP 429"),
    (_obs("페이지가 오류 상태를 반환했습니다: HTTP 404 https://a.example/x"), "http_error", False, "주소를 확인"),
    (_obs("페이지가 오류 상태를 반환했습니다: HTTP 503 https://a.example/"), "http_error", True, "HTTP 503"),
    (_obs("페이지 접속이 30초 안에 끝나지 않았습니다(navigation timeout): https://a.example/", PlaywrightTimeoutError("t")),
     "timeout", True, "시간 초과"),
    (_obs("페이지에 접속할 수 없습니다: https://nope.example/\n원본 오류: Page.goto: net::ERR_NAME_NOT_RESOLVED at https://nope.example/"),
     "network", True, "도메인"),
    (_obs("페이지에 접속할 수 없습니다: https://a.example/\n원본 오류: Page.goto: net::ERR_CONNECTION_RESET at https://a.example/"),
     "network", True, "네트워크"),
    (_obs("Chromium 실행에 실패했습니다. 브라우저가 설치되지 않았을 수 있습니다.\n원본 오류: x"), "browser", True, "브라우저"),
    (_obs("리다이렉트 후 최종 주소가 정책상 허용되지 않습니다(private_ip): http://10.0.0.1/"), "policy", False, "공개 인터넷"),
    (PlaywrightError("Execution context was destroyed, most likely because of a navigation"), "analysis", True, "화면 분석"),
]


@pytest.mark.parametrize("err,kind,retry,phrase", CASES)
def test_classifies_real_observer_messages(err, kind, retry, phrase):
    rec = diagnosis.failure_record(err)
    msg = diagnosis.friendly_error(err)
    assert rec["error_kind"] == kind
    assert rec["error_retry"] is retry
    assert phrase in msg
    assert "https://" not in msg and "원본 오류" not in msg  # 내부 오류 문장·주소를 화면에 내보내지 않는다
    assert rec["error_detail"].startswith(type(err).__name__)  # 운영 확인용 원인은 기록에만


def test_access_failures_are_not_judged_as_ux():
    msg = diagnosis.friendly_error(CASES[0][0])
    assert "사용성 문제로 판정하지 않았습니다" in msg


def test_non_access_errors_keep_previous_messages():
    class TaskDiscoveryError(Exception):
        pass
    assert diagnosis.classify_access_failure(TaskDiscoveryError("x")) is None
    assert diagnosis.friendly_error(TaskDiscoveryError("x")).startswith("과제 후보를 만들지 못했습니다")
    assert diagnosis.friendly_error(ValueError("x")) == "예상하지 못한 오류로 중단됐습니다."


from tests.test_job_queue import QueueTestBase  # noqa: E402


class PrepareFailurePageTest(QueueTestBase):
    """준비 단계가 HTTP 403으로 실패하면: 원인 종류·기록을 남기고, 화면에는 ‘사이트 접근 차단’과 안내만, 다시 진단 버튼은 없다."""

    def test_blocked_site_is_recorded_and_explained(self):
        from unittest.mock import MagicMock
        guest = self.visitor()
        _, did = self.create(guest)
        store = diagnosis.runtime(self.root)[0]
        store.update(did, lambda d: d.update(status="preparing"))
        engine = MagicMock()
        engine.calls_made.return_value = 0
        engine.prepare.side_effect = _obs("페이지가 오류 상태를 반환했습니다: HTTP 403 https://example.com/")
        engine.observe.side_effect = engine.prepare.side_effect
        worker = diagnosis.Worker(store, engine)  # Sandbox 작업(cloud_job)과 같은 준비 경로
        worker._prepare(did)
        d = store.load(did)
        self.assertEqual((d["status"], d["error_kind"], d["error_retry"]), ("failed", "site_blocked", False))
        self.assertIn("HTTP 403", d["error_detail"])
        page = guest.get(f"/d/{did}").get_data(as_text=True)
        self.assertIn('data-kind="site_blocked"', page)
        self.assertIn("사이트 접근 차단", page)
        self.assertNotIn("같은 주소로 다시 진단", page)
        self.assertNotIn("오류 상태를 반환했습니다", page)  # 원본 오류 문장은 화면에 없다
