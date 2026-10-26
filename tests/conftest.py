"""테스트 분류와 공통 설정.

- browser: 로컬 fixture를 실제 Chromium으로 연다(외부 네트워크 없음).
- unit: 그 밖의 테스트(fake LLM 주입, 파일 I/O는 임시 디렉터리).
- live: 실제 외부 사이트/LLM API. DETOUR_LIVE=1일 때만 실행한다(기본 skip).
"""
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

BROWSER_MODULES = {"test_observer", "test_path_executor", "test_browser_safety", "test_outcome_judge_browser"}


def pytest_collection_modifyitems(config, items):
    live_enabled = os.environ.get("DETOUR_LIVE") == "1"
    skip_live = pytest.mark.skip(reason="live 테스트: DETOUR_LIVE=1일 때만 실행")
    for item in items:
        if item.get_closest_marker("live"):
            if not live_enabled:
                item.add_marker(skip_live)
            continue
        module = Path(str(item.fspath)).stem
        item.add_marker(pytest.mark.browser if module in BROWSER_MODULES else pytest.mark.unit)


# 로컬 fixture 서버(127.0.0.1)를 쓰는 기존 브라우저 테스트에만 loopback을 허용하는 정책을 쓴다.
# 운영 기본 정책(browser_safety.default_policy)은 loopback을 거부하므로, 보안 테스트
# 모듈(test_browser_safety)은 이 패치를 받지 않고 엄격한 기본값을 그대로 검증한다.
LOCAL_POLICY_MODULES = {"test_observer", "test_path_executor", "test_outcome_judge_browser"}
OFFLINE_DNS_MODULES = {"test_web_app"}


@pytest.fixture(autouse=True)
def _local_fixture_network_policy(request, monkeypatch):
    if Path(str(request.node.fspath)).stem in LOCAL_POLICY_MODULES:
        from src import browser_safety

        monkeypatch.setattr(browser_safety, "default_policy", lambda: browser_safety.NetworkPolicy.for_local_testing())
    elif Path(str(request.node.fspath)).stem in OFFLINE_DNS_MODULES:
        # 실제 DNS 조회 없이: 공개 호스트 이름은 예시 공인 IP(문서용 대역 아님, 93.184.215.14)로 해석한다.
        # 이름·리터럴 IP 기반 차단(localhost, 사설 IP 등)은 그대로 동작한다.
        from src import browser_safety

        monkeypatch.setattr(
            browser_safety, "default_policy", lambda: browser_safety.NetworkPolicy(resolver=lambda host: ["93.184.215.14"])
        )
    yield
