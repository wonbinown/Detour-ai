"""주소 입력: https:// 없이 넣은 주소도 받는다(gstack 감사 2026-11-16, docs/audits/gstack/01-qa-report.md ISSUE-003).

예전에는 입력란이 type=url이라 `www.naver.com`을 브라우저가 "URL을 입력하세요."로 막았고,
서버(observer.validate_url)도 스킴이 없으면 거부했다. 위험한 스킴·공백·한 단어는 계속 거부한다.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import diagnosis, observer, web_app

H = {"Origin": "http://localhost"}


class ValidateUrlTest(unittest.TestCase):
    def test_bare_hosts_get_https(self):
        cases = {
            "naver.com": "https://naver.com",
            "www.naver.com": "https://www.naver.com",
            "  www.naver.com/path?q=1  ": "https://www.naver.com/path?q=1",
            "//docs.github.com/ko": "https://docs.github.com/ko",
            "localhost:8000": "https://localhost:8000",       # 형식만 통과, 내부 주소 차단은 SSRF 검사가 한다
            "한국.kr": "https://한국.kr",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(observer.validate_url(raw), want)

    def test_full_urls_unchanged(self):
        for raw in ("https://www.gov.kr/", "http://example.com/a?b=c", "HTTPS://Example.com/"):
            with self.subTest(raw=raw):
                self.assertEqual(observer.validate_url(raw), raw)

    def test_other_schemes_and_junk_still_rejected(self):
        for raw in ("javascript:alert(1)", "mailto:a@b.com", "data:text/html,hi", "ftp://example.com/",
                    "not a url", "abc", "", "user@example.com", "http//example.com", "https://"):
            with self.subTest(raw=raw):
                with self.assertRaises(observer.ObserverError):
                    observer.validate_url(raw)


class CreateDiagnosisBareHostTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="urlin_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (patch("src.web_app.PROJECT_ROOT", self.root),
                  patch.dict(os.environ, {"DETOUR_AUTH": "off"}),
                  patch.object(diagnosis.Worker, "submit", lambda *a, **k: None),
                  patch("src.web_app._unsafe_url_reason", lambda u: None)):
            p.start()
            self.addCleanup(p.stop)
        self.c = web_app.app.test_client()

    def test_bare_host_creates_diagnosis_with_https(self):
        r = self.c.post("/diagnoses", data={"url": "www.example.com"}, headers=H)
        self.assertEqual(r.status_code, 303, r.data[:300])
        did = r.headers["Location"].rstrip("/").split("/")[-1]
        d = diagnosis.DiagnosisStore(self.root).load(did)
        self.assertEqual(d["url"], "https://www.example.com")

    def test_dangerous_or_junk_input_still_400(self):
        for raw in ("javascript:alert(1)", "not a url"):
            with self.subTest(raw=raw):
                self.assertEqual(self.c.post("/diagnoses", data={"url": raw}, headers=H).status_code, 400)

    def test_inputs_do_not_force_browser_url_validation(self):
        page = self.c.get("/").data.decode("utf-8")
        self.assertIn('type="text" id="url" name="url"', page)
        self.assertIn('inputmode="url"', page)
        self.assertNotIn('type="url"', page)
        self.assertNotIn('type="url"', self.c.get("/challenges").data.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
