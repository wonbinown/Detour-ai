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
