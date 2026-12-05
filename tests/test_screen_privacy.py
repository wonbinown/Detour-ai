"""D-100 개인정보 가림: 관찰 첫 화면·실행 단계·휴대폰 화면이 같은 가림 정책을 쓰고, 입력칸 자리가 실제로 가려지는지 픽셀로 확인한다."""
import base64
import functools
import http.server
import threading
from pathlib import Path

import pytest

from src import observer, path_executor, screen_privacy, ui_audit

FIX = Path(__file__).resolve().parent / "fixtures_ui_audit"
MASK_RGB = (0x7A, 0x82, 0x7C)


@pytest.fixture(scope="module")
def base_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX))
    handler.log_message = lambda *a, **k: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _pixel(image_bytes: bytes, x: int, y: int, mime="image/png"):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        rgb = pg.evaluate("""async ([src, x, y]) => { const img = new Image(); img.src = src; await img.decode();
            const c = document.createElement('canvas'); c.width = img.width; c.height = img.height; const g = c.getContext('2d');
            g.drawImage(img, 0, 0); return Array.from(g.getImageData(x, y, 1, 1).data).slice(0, 3); }""",
                          [f"data:{mime};base64," + base64.b64encode(image_bytes).decode(), x, y])
        b.close()
    return tuple(rgb)


def test_one_policy_everywhere():
    assert path_executor.SCREENSHOT_MASK_SELECTOR == screen_privacy.MASK_SELECTOR == ui_audit.MASK_SELECTOR
    assert path_executor.safe_screenshot.__code__.co_names.count("screen_privacy") == 1
    assert ui_audit.masked_jpeg is screen_privacy.masked_jpeg


def test_observation_screenshot_masks_inputs(tmp_path, base_url, monkeypatch):
    monkeypatch.delenv("DETOUR_DIAGNOSIS_UI_AUDIT", raising=False)
    r = observer.run_observer(f"{base_url}/form_privacy.html", True, tmp_path)
    png = (Path(r["run_dir"]) / "screenshot.png").read_bytes()
    assert _pixel(png, 190, 140) == MASK_RGB, "관찰 첫 화면의 입력칸이 가려져야 한다(D-100)"
    import json
    ev = json.loads((Path(r["run_dir"]) / "evidence.json").read_text(encoding="utf-8"))
    assert ev["page"]["screenshot_policy"]["version"] == 2
    assert "hong.gildong" not in json.dumps(ev, ensure_ascii=False), "입력칸 값은 관찰 기록에 남지 않는다"


def test_mobile_screenshot_masks_inputs(tmp_path, base_url, monkeypatch):
    monkeypatch.setenv("DETOUR_DIAGNOSIS_UI_AUDIT", "1")
    r = observer.run_observer(f"{base_url}/form_privacy.html", True, tmp_path, audit_mode="detailed")
    jpg = (Path(r["run_dir"]) / "screenshot_mobile.jpg").read_bytes()
    px = _pixel(jpg, 190, 140, "image/jpeg")
    assert all(abs(a - b) <= 6 for a, b in zip(px, MASK_RGB)), px


def test_redact_text():
    t = screen_privacy.redact_text("담당 02-1234-5678 · 문의 help@example.com · 010 1234 5678 · ©2001-2026 · 1588-1234")
    assert "02-1234" not in t and "help@" not in t and "010 1234" not in t and "1588-1234" not in t
    assert "2001-2026" in t and t.count("(가림)") == 4
