"""D-107: 동양미래대 진단 녹화에서 나온 1번 그룹(진단 결과를 틀리게 만드는 문제) 회귀 테스트. 실제 모델·사이트 없이 확인한다."""
import json
import struct
import tempfile
import zlib
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from src import diagnosis_view, observer, quick_ux, task_discovery


def _png(path: Path, w: int, h: int) -> None:
    raw = b"".join(b"\x00" + b"\x00" * w * 3 for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def test_evidence_boxes_include_text_blocks_and_below_fold():
    """추천 근거: 본문 글(C-번호)도 찾고, 첫 화면 밖 근거는 위치 없이 글자만 남긴다(기본 문구 반복 대신)."""
    root = Path(tempfile.mkdtemp())
    d = root / "data" / "runs" / "R1"
    d.mkdir(parents=True)
    _png(d / "screenshot.png", 100, 50)
    (d / "evidence.json").write_text(json.dumps({
        "elements": [{"element_id": "E-0001", "text": "입학", "in_viewport": True, "bounding_box": {"x": 10, "y": 5, "width": 20, "height": 10}}],
        "content_blocks": [{"content_id": "C-0001", "text": "2027학년도 수시모집 요강", "in_viewport": True,
                            "bounding_box": {"x": 50, "y": 25, "width": 40, "height": 10}},
                           {"content_id": "C-0002", "text": "창의코딩 대회 12.1~12.20", "in_viewport": False,
                            "bounding_box": {"x": 0, "y": 900, "width": 40, "height": 10}}]}, ensure_ascii=False), encoding="utf-8")
    boxes = diagnosis_view.observation_boxes(root, "R1")
    assert boxes["E-0001"]["left"] == 10.0 and boxes["C-0001"]["top"] == 50.0
    assert boxes["C-0002"]["left"] is None and boxes["C-0002"]["text"].startswith("창의코딩")


def test_rank_candidates_menu_first_dated_banner_last():
    trimmed = {"elements": [{"element_id": "E-0001", "text": "입학", "in_nav": True},
                            {"element_id": "E-0002", "text": "건국대 연계편입 모집 12.1~12.10", "in_nav": False}],
               "content_blocks": [{"content_id": "C-0001", "text": "창의코딩 대회 2026.12.20(토)"},
                                  {"content_id": "C-0002", "text": "학과별 교육과정 안내"}]}
    cands = [{"task_id": "T-001", "task": "연계편입 모집 조건을 확인한다", "evidence_ids": ["E-0002"]},
             {"task_id": "T-002", "task": "대회 참가 방법을 확인한다", "evidence_ids": ["C-0001"]},
             {"task_id": "T-003", "task": "학과 교육과정을 확인한다", "evidence_ids": ["C-0002"]},
             {"task_id": "T-004", "task": "신입학 모집요강을 찾는다", "evidence_ids": ["E-0001", "C-0001"]}]
    out = task_discovery.rank_candidates(cands, trimmed)
    assert [c["task"] for c in out] == ["신입학 모집요강을 찾는다", "학과 교육과정을 확인한다",
                                        "연계편입 모집 조건을 확인한다", "대회 참가 방법을 확인한다"]
    assert [c["task_id"] for c in out] == ["T-001", "T-002", "T-003", "T-004"]
    assert "in_nav" in task_discovery.SYSTEM_PROMPT and "그날의 소식" in task_discovery.SYSTEM_PROMPT


def test_observer_keeps_image_alt_and_menu_flag():
    """로고 링크 안 이미지 alt를 이름 후보로 저장한다(빠른 점검이 '이름 없음'으로 잘못 잡지 않게). 머리말·메뉴 안인지도 남긴다."""
    html = """<html><body><header><a href="/"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="동양미래대학교" width="80" height="20"></a>
      <nav><a href="/adm">입학</a></nav></header><main><a href="/x"><span class="ico" style="display:inline-block;width:20px;height:20px"></span></a></main></body></html>"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        raw = page.evaluate(observer._EXTRACTION_JS)
        b.close()
    els, _ = observer.process_raw_elements(raw)
    logo = next(e for e in els if e["href"].endswith("/"))
    assert logo["text"] == "" and logo["name_hint"] == "동양미래대학교" and logo["in_nav"]
    assert next(e for e in els if e["text"] == "입학")["in_nav"]
    named = [e for e in els if quick_ux._name(e)]
    assert logo in named, "alt가 있는 로고는 이름이 있는 링크로 본다"
    nameless = [e for e in els if not quick_ux._name(e)]
    assert len(nameless) == 1 and "name_hint" in nameless[0]
    f = next(x for x in quick_ux.check({"page": {"title": "동양미래대학교"}, "elements": els, "content_blocks": []})["findings"]
             if x["key"] == "nameless")
    assert "alt)와 title도 비어 있었습니다" in json.dumps(f, ensure_ascii=False) and len(f["evidence"]) == 1
