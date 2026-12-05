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

BROWSER_MODULES = {"test_observer", "test_path_executor", "test_browser_safety", "test_e2e_mock_pipeline", "test_ui_e2e", "test_run_pipeline", "test_live_e2e", "test_diagnosis_e2e", "test_motion", "test_phase1", "test_platform_db", "test_reviews", "test_step_evidence", "test_task_sets", "test_run_stop_e2e", "test_cloud", "test_storage_neon", "test_diag_trust_browser", "test_ui_audit", "test_screen_privacy", "test_visual_review", "test_executor_nav"}


# D-103: 새 진단 기능은 운영 기본값이 켜짐이다. 기존 테스트는 예전 동작(꺼짐)을 기준으로 쓰였으므로 테스트 세션에서만 끈다.
# 새 기능 테스트는 필요한 플래그를 직접 켜고, 기본값이 켜짐인지는 test_ui_audit.test_flag_defaults_on_in_production이 확인한다.
for _flag in ("DETOUR_DIAGNOSIS_UI_AUDIT", "DETOUR_DIAGNOSIS_DETAILED", "DETOUR_DIAGNOSIS_VISUAL", "DETOUR_DIAGNOSIS_NAV"):
    os.environ.setdefault(_flag, "0")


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
LOCAL_POLICY_MODULES = {"test_observer", "test_path_executor", "test_e2e_mock_pipeline", "test_ui_e2e", "test_run_pipeline", "test_diagnosis_e2e", "test_task_sets", "test_run_stop_e2e", "test_cloud", "test_storage_neon", "test_diag_trust_browser", "test_ui_audit", "test_screen_privacy", "test_visual_review", "test_executor_nav"}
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


@pytest.fixture(autouse=True, scope="session")
def _usage_log_to_tmp(tmp_path_factory):
    """테스트 중 LLM 사용량 기록이 프로젝트 data/에 쌓이지 않게 한다."""
    path = tmp_path_factory.mktemp("llm_usage") / "llm_usage.jsonl"
    old = os.environ.get("DETOUR_LLM_USAGE_LOG")
    os.environ["DETOUR_LLM_USAGE_LOG"] = str(path)
    yield
    if old is None:
        os.environ.pop("DETOUR_LLM_USAGE_LOG", None)
    else:
        os.environ["DETOUR_LLM_USAGE_LOG"] = old
