"""observer.py에 대한 unittest 테스트.

로컬 HTML fixture를 간단한 HTTP 서버로 띄워서 검증한다. 실제 공개 사이트나
외부 네트워크에 의존하지 않는다. 테스트 출력은 매번 새 임시 디렉터리를
project_root로 사용하므로 실제 prjprd/data/evidence.json을 건드리지 않는다.
"""

import http.server
import json
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

sys.path.insert(0, str(PROJECT_ROOT))

from src import observer  # noqa: E402


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _FixtureHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format, *args):  # noqa: A002 - 테스트 출력을 조용히 유지
        pass


class ObserverTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.httpd = http.server.HTTPServer(("127.0.0.1", cls.port), _FixtureHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.fixture_url = f"{cls.base_url}/observer_test.html"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="observer_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _run(self, url=None):
        url = url or self.fixture_url
        outcome = observer.run_observer(url, headless=True, project_root=self.tmp_dir)
        latest_path = self.tmp_dir / "data" / "evidence.json"
        with open(latest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return outcome, data

    def _elements_by_tag(self, data, tag):
        return [e for e in data["elements"] if e["tag"] == tag]

    # ---- 1. 필수 필드 + 연속 element_id ----

    def test_required_fields_and_sequential_ids(self):
        _, data = self._run()
        self.assertIn("page", data)
        self.assertIn("elements", data)
        self.assertIn("excluded_elements", data)

        required_fields = {
            "element_id", "tag", "role", "text", "aria_label", "href",
            "input_type", "placeholder", "visible", "in_viewport",
            "bounding_box", "section_heading", "is_interactive",
            "link_behavior_hint",
            "name_hint",  # D-107: 글자가 없을 때 안의 이미지 alt·title
            "in_nav",  # D-107: 머리말·주 메뉴 안
        }
        self.assertGreater(len(data["elements"]), 0)
        for el in data["elements"]:
            self.assertEqual(required_fields, set(el.keys()))
            self.assertTrue(el["is_interactive"])
            self.assertTrue(el["visible"])
            self.assertTrue(el["in_viewport"])

        ids = [el["element_id"] for el in data["elements"]]
        expected = [f"E-{i:04d}" for i in range(1, len(ids) + 1)]
        self.assertEqual(ids, expected)

    # ---- 2. 제외 조건과 제외 사유 ----

    def test_exclusion_reasons(self):
        _, data = self._run()
        by_reason = {}
        for item in data["excluded_elements"]:
            self.assertEqual(set(item.keys()), {"tag", "excluded_reason"})
            by_reason.setdefault(item["excluded_reason"], []).append(item)

        for expected_reason in (
            "password_input",
            "sensitive_autocomplete",
            "hidden_input",
            "disabled",
            "not_visible",
            "outside_viewport",
            "empty_name",
        ):
            self.assertIn(expected_reason, by_reason, f"{expected_reason} 사유가 없음")

    # ---- 3. 상대 URL 변환 + possible_toggle ----

    def test_relative_url_and_toggle_hint(self):
        _, data = self._run()
        links = self._elements_by_tag(data, "a")
        by_text = {el["text"]: el for el in links}

        self.assertIn("상대 링크", by_text)
        self.assertTrue(by_text["상대 링크"]["href"].startswith(self.base_url))
        self.assertIsNone(by_text["상대 링크"]["link_behavior_hint"])

        self.assertIn("토글 링크", by_text)
        self.assertEqual(by_text["토글 링크"]["link_behavior_hint"], "possible_toggle")

        self.assertIn("절대 링크", by_text)
        self.assertEqual(by_text["절대 링크"]["href"], "https://example.com/absolute")
        self.assertIsNone(by_text["절대 링크"]["link_behavior_hint"])

    # ---- 4. 중복 제거 ----

    def test_deduplication(self):
        _, data = self._run()
        dup_like = [
            el for el in data["elements"]
            if el["tag"] == "input" and el["aria_label"] == "중복 대상"
        ]
        self.assertEqual(len(dup_like), 1)

    # ---- 5. 입력값이 JSON에 포함되지 않음 ----

    def test_input_values_not_captured(self):
        _, data = self._run()
        raw_json_text = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("이미 입력된 이름", raw_json_text)
        self.assertNotIn("hunter2", raw_json_text)
        self.assertNotIn("secret-token", raw_json_text)

        normal_input = next(
            el for el in data["elements"]
            if el["tag"] == "input" and el["placeholder"] == "이름을 입력하세요"
        )
        self.assertEqual(normal_input["text"], "")

    # ---- 6. UTF-8 한글 저장 ----

    def test_utf8_korean_saved(self):
        self._run()
        latest_path = self.tmp_dir / "data" / "evidence.json"
        raw_bytes = latest_path.read_bytes()
        text = raw_bytes.decode("utf-8")
        self.assertIn("토글 링크", text)
        # ensure_ascii=False라면 한글이 \\uXXXX로 이스케이프되지 않는다.
        self.assertNotIn("\\u", text)

    # ---- 7. 재실행 시 이전 실행 결과 보존 ----

    def test_rerun_preserves_previous_run(self):
        outcome1, _ = self._run()
        run_dir_1 = self.tmp_dir / "data" / "runs" / outcome1["run_id"]
        self.assertTrue((run_dir_1 / "evidence.json").exists())
        self.assertTrue((run_dir_1 / "screenshot.png").exists())

        outcome2, _ = self._run()
        self.assertNotEqual(outcome1["run_id"], outcome2["run_id"])

        self.assertTrue((run_dir_1 / "evidence.json").exists())
        self.assertTrue((run_dir_1 / "screenshot.png").exists())
        run_dir_2 = self.tmp_dir / "data" / "runs" / outcome2["run_id"]
        self.assertTrue((run_dir_2 / "evidence.json").exists())
        self.assertTrue((run_dir_2 / "screenshot.png").exists())

    # ---- 8. 접속 실패 / HTTP 오류 시 최신 성공 결과 보존 ----

    def test_connection_failure_preserves_latest_success(self):
        self._run()
        latest_path = self.tmp_dir / "data" / "evidence.json"
        before_bytes = latest_path.read_bytes()

        dead_port = _free_port()
        with self.assertRaises(observer.ObserverError):
            observer.run_observer(
                f"http://127.0.0.1:{dead_port}/does-not-exist.html",
                headless=True,
                project_root=self.tmp_dir,
            )

        after_bytes = latest_path.read_bytes()
        self.assertEqual(before_bytes, after_bytes)

    def test_http_error_status_preserves_latest_success(self):
        self._run()
        latest_path = self.tmp_dir / "data" / "evidence.json"
        before_bytes = latest_path.read_bytes()

        with self.assertRaises(observer.ObserverError):
            observer.run_observer(
                f"{self.base_url}/this-page-does-not-exist.html",
                headless=True,
                project_root=self.tmp_dir,
            )

        after_bytes = latest_path.read_bytes()
        self.assertEqual(before_bytes, after_bytes)

    # ---- content_blocks: 본문 근거 수집 ----

    def _content_by_text(self, data):
        return {b["text"]: b for b in data["content_blocks"]}

    def test_content_blocks_basic_collection(self):
        _, data = self._run()
        self.assertIn("content_blocks", data)
        by_text = self._content_by_text(data)

        self.assertIn("본문 영역 제목", by_text)
        self.assertEqual(by_text["본문 영역 제목"]["tag"], "h1")

        self.assertIn("이것은 본문 섹션의 첫 번째 문단입니다.", by_text)
        self.assertEqual(by_text["이것은 본문 섹션의 첫 번째 문단입니다."]["tag"], "p")

        self.assertIn("일반 목록 항목입니다.", by_text)
        self.assertEqual(by_text["일반 목록 항목입니다."]["tag"], "li")

        self.assertIn("용어", by_text)
        self.assertEqual(by_text["용어"]["tag"], "dt")
        self.assertIn("용어에 대한 설명입니다.", by_text)
        self.assertEqual(by_text["용어에 대한 설명입니다."]["tag"], "dd")

        required_fields = {
            "content_id", "tag", "text", "heading", "visible",
            "in_viewport", "bounding_box",
        }
        for block in data["content_blocks"]:
            self.assertEqual(required_fields, set(block.keys()))

        ids = [b["content_id"] for b in data["content_blocks"]]
        expected = [f"C-{i:04d}" for i in range(1, len(ids) + 1)]
        self.assertEqual(ids, expected)

    def test_content_scope_and_observation_scope_fields(self):
        _, data = self._run()
        self.assertEqual(data["page"]["content_scope"], "rendered_document_text")
        self.assertEqual(data["page"]["observation_scope"], "initial_viewport")

    def test_content_blocks_heading_link(self):
        _, data = self._run()
        by_text = self._content_by_text(data)

        self.assertEqual(
            by_text["이것은 본문 섹션의 첫 번째 문단입니다."]["heading"], "본문 영역 제목"
        )
        self.assertEqual(by_text["일반 목록 항목입니다."]["heading"], "하위 제목")
        self.assertEqual(by_text["용어"]["heading"], "하위 제목")
        self.assertEqual(by_text["용어에 대한 설명입니다."]["heading"], "하위 제목")

    def test_content_blocks_offscreen_included(self):
        _, data = self._run()
        by_text = self._content_by_text(data)
        self.assertIn("화면 밖 문단이지만 저장돼야 합니다.", by_text)
        block = by_text["화면 밖 문단이지만 저장돼야 합니다."]
        self.assertTrue(block["visible"])
        self.assertFalse(block["in_viewport"])

    def test_content_blocks_hidden_excluded(self):
        _, data = self._run()
        by_text = self._content_by_text(data)
        self.assertNotIn("숨겨진 문단이라 제외돼야 합니다.", by_text)

    def test_content_blocks_nav_and_footer_excluded(self):
        _, data = self._run()
        by_text = self._content_by_text(data)
        self.assertNotIn("내비게이션 제목(제외돼야 함)", by_text)
        self.assertNotIn("내비게이션 문단(제외돼야 함)", by_text)
        self.assertNotIn("푸터 문단(제외돼야 함)", by_text)
        self.assertNotIn("본문 안에 중첩된 footer 문단(제외돼야 함)", by_text)

    def test_content_blocks_korean_utf8(self):
        self._run()
        latest_path = self.tmp_dir / "data" / "evidence.json"
        text = latest_path.read_bytes().decode("utf-8")
        self.assertIn("본문 영역 제목", text)
        self.assertNotIn("\\u", text)

    def test_content_blocks_deduplication(self):
        _, data = self._run()
        dup_like = [
            b for b in data["content_blocks"]
            if b["text"] == "중복 테스트 문단입니다."
        ]
        self.assertEqual(len(dup_like), 1)

    def test_content_blocks_nested_tags_not_duplicated(self):
        _, data = self._run()
        by_text = self._content_by_text(data)

        self.assertIn("바깥 목록 텍스트", by_text)
        self.assertEqual(by_text["바깥 목록 텍스트"]["tag"], "li")

        self.assertIn("안쪽 문단 텍스트입니다.", by_text)
        self.assertEqual(by_text["안쪽 문단 텍스트입니다."]["tag"], "p")

        # 바깥 li의 텍스트에 안쪽 p의 텍스트가 섞여 들어가면 안 된다(중첩 중복 방지).
        self.assertNotIn("안쪽", by_text["바깥 목록 텍스트"]["text"])


if __name__ == "__main__":
    unittest.main()
