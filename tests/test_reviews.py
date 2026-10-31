"""F2 사람 검수 — 여러 검수, 검수자별 의견·이유·근거, 의견 차이, 최종 판단(AI 판정과 별도), 이력 보존.
로그인이 없으므로 이름은 '입력한 이름'으로만 다룬다. LLM 호출 없음(저장된 기록 형식의 fixture만)."""

import hashlib
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src import diagnosis, reviews, web_app
from tests.test_diagnosis_flow import write_run
from tests.test_motion import completed_diagnosis


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class ReviewStoreTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="f2_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        write_run(self.root, "RUN1", verdict="SUCCESS", clicks=2)

    def test_reviews_are_appended_never_overwritten(self):
        reviews.add_review(self.root, "RUN1", "agree", "요금표가 보인다", reviewer="민지", evidence=["step-2", "bogus", "verdict"])
        reviews.add_review(self.root, "RUN1", "disagree", "다시 보니 이전 연도 요금표", reviewer="민지")
        s = reviews.summary(self.root, "RUN1")
        self.assertEqual(len(s["reviews"]), 2)                     # 이력은 둘 다 남는다
        self.assertEqual([r["choice"] for r in s["opinions"]], ["disagree"])  # 같은 이름은 최근 것만 의견으로
        self.assertEqual(s["reviews"][0]["evidence"], ["step-2", "verdict"])  # 허용한 근거 형식만
        self.assertEqual(s["reviews"][0]["identity"], "self_reported")
        lines = reviews.log_path(self.root, "RUN1").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)

    def test_disagreement_then_final_decision(self):
        reviews.add_review(self.root, "RUN1", "agree", "", reviewer="A")
        reviews.add_review(self.root, "RUN1", "disagree", "", reviewer="B")
        s = reviews.summary(self.root, "RUN1")
        self.assertEqual((s["status"], s["effective_choice"], s["disagreement"]), ("split", None, True))
        self.assertIn("검수자 의견이 갈림", reviews.summary_text(s))
        with self.assertRaises(reviews.ReviewError):
            reviews.add_final(self.root, "RUN1", "confirm", "   ")  # 이유 필수
        reviews.add_final(self.root, "RUN1", "not_reached", "도착 화면에 올해 요금표가 없다", decider="리드")
        s = reviews.summary(self.root, "RUN1")
        self.assertEqual((s["status"], s["effective_choice"]), ("final", "disagree"))
        self.assertTrue(s["disagreement"])  # 최종 판단이 있어도 갈렸던 의견은 그대로 보인다
        self.assertEqual(reviews.summary_text(s), "최종 판단: 도달하지 못함으로 정정")

    def test_anonymous_reviews_count_as_different_people(self):
        reviews.add_review(self.root, "RUN1", "agree")
        reviews.add_review(self.root, "RUN1", "agree")
        s = reviews.summary(self.root, "RUN1")
        self.assertEqual((s["status"], len(s["opinions"])), ("agreed", 2))

    def test_ai_judgement_and_legacy_file_are_untouched(self):
        judgement = self.root / "data" / "judgements" / "RUN1" / "judgement.json"
        legacy = self.root / "data" / "human_reviews" / "RUN1.json"
        legacy.parent.mkdir(parents=True)
        legacy.write_text(json.dumps({"choice": "agree", "reason": "예전 검수", "reviewed_at": "2026-10-30T00:00:00+00:00"}), encoding="utf-8")
        before = (digest(judgement), digest(legacy))
        reviews.add_review(self.root, "RUN1", "disagree", "새 검수", reviewer="C")
        s = reviews.summary(self.root, "RUN1")
        self.assertEqual([r["source"] for r in s["reviews"]], ["legacy_file", "web_form"])  # 예전 검수가 첫 기록
        self.assertEqual(s["status"], "split")
        self.assertEqual((digest(judgement), digest(legacy)), before)

    def test_broken_line_is_skipped_and_bad_ids_rejected(self):
        reviews.add_review(self.root, "RUN1", "agree", reviewer="A")
        with open(reviews.log_path(self.root, "RUN1"), "a", encoding="utf-8") as f:
            f.write('{"type": "review", "choi')  # 덧붙이던 중 멈춘 줄
        self.assertEqual(len(reviews.summary(self.root, "RUN1")["reviews"]), 1)
        with self.assertRaises(reviews.ReviewError):
            reviews.add_review(self.root, "../etc", "agree")
        with self.assertRaises(reviews.ReviewError):
            reviews.add_review(self.root, "RUN1", "maybe")

    def test_report_and_home_counts_use_the_human_conclusion(self):
        d = completed_diagnosis(self.root, {"T-001": ("PA", "SUCCESS", 1, None), "T-002": ("PB", "FAILURE", 1, None)})
        reviews.add_review(self.root, "PA", "agree", reviewer="A")
        reviews.add_review(self.root, "PA", "disagree", reviewer="B")   # 갈림
        reviews.add_review(self.root, "PB", "disagree", reviewer="A")
        reviews.add_final(self.root, "PB", "confirm", "다시 보니 판정이 맞다")  # 최종 판단이 의견보다 우선
        rep = diagnosis.build_report(self.root, diagnosis.DiagnosisStore(self.root).load(d["diagnosis_id"]))
        self.assertEqual((rep["reviewed"], rep["agreed"], rep["disagreed"]), (2, 1, 0))
        q = diagnosis.review_agreement(self.root)
        self.assertEqual((q["agree"], q["disagree"], q["split"], q["rate"]), (1, 0, 1, 100))


class ReviewRoutesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="f2r_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.client = web_app.app.test_client()
        self.diag = completed_diagnosis(self.root, {"T-001": ("PA", "SUCCESS", 2, None)})
        write_run(self.root, "LEGACY1")  # 진단 밖 기록도 검수할 수 있다

    def test_post_review_and_final_with_safe_redirects(self):
        task_url = f"/d/{self.diag['diagnosis_id']}/t/T-001"
        r = self.client.post("/runs/PA/reviews", data={"choice": "agree", "reason": "보인다", "reviewer": "A",
                                                       "evidence": ["step-1", "step-arrival"], "next": task_url})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["Location"], f"{task_url}?saved=review#review")
        evil = self.client.post("/runs/PA/reviews", data={"choice": "agree", "next": "https://evil.example/"})
        self.assertEqual(evil.headers["Location"], "/runs/PA?saved=review#review")
        self.assertEqual(self.client.post("/runs/NOPE/reviews", data={"choice": "agree"}).status_code, 404)
        self.assertEqual(self.client.post("/runs/PA/reviews", data={"choice": "x"}).status_code, 400)
        self.assertEqual(self.client.post("/runs/LEGACY1/final", data={"decision": "confirm", "reason": "r"}).status_code, 400)  # 검수 없음
        r = self.client.post("/runs/PA/final", data={"decision": "confirm", "reason": "두 검수 모두 확인", "next": task_url})
        self.assertEqual(r.status_code, 303)
        final = reviews.summary(self.root, "PA")["final"]
        self.assertEqual(final["based_on"], [e["id"] for e in reviews.summary(self.root, "PA")["opinions"]])
        body = self.client.get(task_url + "?saved=final").data.decode("utf-8")
        self.assertIn("최종 판단을 남겼습니다.", body)
        self.assertIn("AI 판정 확정", body)
        self.assertIn("사람 검수: 최종 판단: AI 판정 확정", body)  # 요약 칸에도 이어진다

    def test_legacy_run_page_has_the_same_panel_and_old_route_still_works(self):
        body = self.client.get("/runs/LEGACY1").data.decode("utf-8")
        self.assertIn('data-testid="review-panel"', body)
        self.assertIn('action="/runs/LEGACY1/reviews"', body)
        self.assertIn('data-testid="final-disabled"', body)  # 검수 전에는 최종 판단을 막고 이유를 보여 준다
        old = self.client.post(f"/d/{self.diag['diagnosis_id']}/t/T-001/review", data={"choice": "unsure", "reason": "애매"})
        self.assertEqual(old.status_code, 303)
        self.assertEqual(reviews.summary(self.root, "PA")["reviews"][-1]["choice"], "unsure")


class ReviewBrowserTest(unittest.TestCase):
    def test_two_reviewers_disagree_then_final_decision(self):
        from playwright.sync_api import sync_playwright
        from werkzeug.serving import make_server

        root = Path(tempfile.mkdtemp(prefix="f2b_"))
        self.addCleanup(shutil.rmtree, root, True)
        diag = completed_diagnosis(root, {"T-001": ("PA", "SUCCESS", 2, None)})
        with patch("src.web_app.PROJECT_ROOT", root), patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"}):
            server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            url = f"http://127.0.0.1:{server.server_port}/d/{diag['diagnosis_id']}/t/T-001"
            with sync_playwright() as p:
                b = p.chromium.launch()
                for width in (1440, 390):
                    page = b.new_page(viewport={"width": width, "height": 900}, reduced_motion="reduce")
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(url)
                    if width == 1440:
                        self.assertTrue(page.locator("[data-testid=final-disabled]").is_visible())  # 검수 전에는 최종 판단 불가

                        for name, choice in (("민지", "agree"), ("준호", "disagree")):
                            page.check(f"[data-testid=review-form] input[value={choice}]")
                            page.fill("#review-reason", f"{name}의 이유")
                            page.check("[data-testid=review-form] input[value=step-1]")
                            page.fill("#review-name", name)
                            page.click("[data-testid=review-form] button[type=submit]")
                            page.wait_for_selector(".review-panel .saved")
                        self.assertIn("검수자 의견이 갈림", page.inner_text("[data-testid=review-state]"))
                        self.assertTrue(page.locator("[data-testid=review-split]").is_visible())  # 이견이면 이력이 펼쳐져 있다
                        self.assertEqual(page.locator(".review-item").count(), 2)
                        page.click(".review-item >> nth=0 >> a")  # 근거 링크 → 그 단계
                        self.assertTrue(page.url.endswith("#step-1"))
                        page.check(".final-form input[value=reached]")
                        page.fill("#final-reason", "도착 화면 머리말에 목표 문구가 있다")
                        page.click(".final-form button[type=submit]")
                        page.wait_for_selector(".final-current")
                        self.assertIn("목표 도달로 정정", page.inner_text("[data-testid=final-decision]"))
                        self.assertIn("최종 판단", page.inner_text("[data-testid=result-summary]"))
                        self.assertIn("목표 도달", page.inner_text("[data-testid=verdict]"))  # AI 판정 표시는 그대로
                    self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
                    self.assertEqual(errors, [])
                    page.close()
                b.close()
        s = reviews.summary(root, "PA")
        self.assertEqual((len(s["reviews"]), s["final"]["decision"]), (2, "reached"))


if __name__ == "__main__":
    unittest.main()
