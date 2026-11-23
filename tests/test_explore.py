"""D-049 사이트 탐색: 운영팀 등록 사이트(초기 18개) + 공개 진단. 집계 둘이 따로 세지고, 비공개·공개 취소 진단은 어디에도 없다.
실제 Postgres(pgserver)와 실제 진단 기록(동양미래대 실행)을 복제해 쓴다. LLM은 가짜."""
import json
import os
import re
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src import community_hub, diagnosis, web_app
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres

pytestmark = pytest.mark.unit
SRC = Path(__file__).resolve().parents[1] / "data"
RUN = "20261031T070643674800Z_227eaf5d"


def counts(page: str) -> tuple:
    m = re.search(r"등록 사이트 <b>(\d+)</b>개 · 공개 진단이 있는 사이트 <b>(\d+)</b>개", page)
    return int(m.group(1)), int(m.group(2))


def names(page: str) -> list:
    return re.findall(r'<h[23] class="xp-name"><a href="[^"]+">([^<]+)</a>', page)


@unittest.skipUnless((SRC / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
class ExploreTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.more = patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"})
        self.more.start()
        with community_hub._db(self.root) as conn:
            conn.execute("TRUNCATE hub_reports, hub_comments, hub_agrees, hub_flags, hub_issue_status, hub_sites")
            conn.commit()
        community_hub._seeded.clear()
        for sub in ("path_runs", "judgements", "friction_analysis"):
            if (SRC / sub / RUN).exists():
                shutil.copytree(SRC / sub / RUN, self.root / "data" / sub / RUN)

    def tearDown(self):
        self.more.stop()
        super().tearDown()

    def owned_diagnosis(self, client) -> str:
        client.post("/auth/signup", data={"email": "owner@example.com", "password": "password123", "name": "소유자"})
        store = diagnosis.DiagnosisStore(self.root)
        d = store.create("https://www.dongyang.ac.kr/", None)
        with client.session_transaction() as s:
            ws = s["ws"]
        store.update(d["diagnosis_id"], lambda x: x.update(
            workspace_id=ws, status="completed", finished_at="2026-10-31T07:10:00+00:00",
            tasks=[{"task_id": "T-001", "goal": "자퇴 방법을 확인한다", "status": "done", "enabled": True, "path_run_id": RUN}]))
        return d["diagnosis_id"]

    def test_seed_is_idempotent_and_keeps_operator_edits(self):
        seed = json.loads(community_hub.SEED_FILE.read_text(encoding="utf-8"))["sites"]
        self.assertEqual(len(seed), 18)
        self.assertEqual({c: sum(1 for s in seed if s["category"] == c) for c in community_hub.CATEGORIES},
                         {c: 3 for c in community_hub.CATEGORIES})
        self.assertEqual(community_hub.seed_sites(self.root), 18)
        with community_hub._db(self.root) as conn:
            conn.execute("UPDATE hub_sites SET description = ?, updated_by = 'admin' WHERE site_key = 'inflearn.com'", ("운영 중 고친 설명",))
            conn.commit()
        self.assertEqual(community_hub.seed_sites(self.root), 0)  # 다시 돌려도 새로 넣는 것 없음
        with community_hub._db(self.root) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM hub_sites").fetchone()[0], 18)
            self.assertEqual(conn.execute("SELECT description FROM hub_sites WHERE site_key = 'inflearn.com'").fetchone()[0], "운영 중 고친 설명")

    def test_filters_counts_and_empty_states(self):
        # 공개 진단이 없는 상태를 본다. 운영팀 정밀 진단(D-077)은 따로 확인하므로 여기서는 비운다
        from unittest.mock import patch as _patch
        from src import ops_diagnoses
        empty = self.root / "no_ops"
        empty.mkdir(exist_ok=True)
        p = _patch.object(ops_diagnoses, "DIR", empty)
        p.start()
        self.addCleanup(p.stop)
        c = self.visitor()
        page = c.get("/explore").get_data(as_text=True)
        self.assertEqual(counts(page), (18, 0))  # 사이트 정보만으로는 '공개 진단이 있는 사이트'가 늘지 않는다
        self.assertIn('data-testid="explore-no-public"', page)
        self.assertNotIn('data-testid="explore-featured"', page)  # 실제 사례가 없으면 사례 영역 없음
        self.assertNotIn("xp-verdict", page)  # 판정 표시 없음
        self.assertIn("진단해 볼 과제", page)
        for label in ("분야", "진단 상태", "정렬"):
            self.assertIn(f">{label}</label>", page)
        self.assertEqual(len(names(page)), 18)  # 전체: 분야별로 나눠 모두
        groups = re.findall(r'data-testid="explore-group-(\w+)"', page)
        self.assertEqual(groups, list(community_hub.CATEGORIES))  # 분야 순서대로
        edu_sec = page[page.index('data-testid="explore-group-education"'):page.index('data-testid="explore-group-shopping"')]
        self.assertEqual(sorted(names(edu_sec)), sorted(["인프런", "패스트캠퍼스", "K-MOOC"]))
        with patch.object(community_hub, "SITE_PAGE", 2):  # 분야 하나를 고르면 페이지 나누기
            self.assertEqual(len(names(c.get("/explore?category=education").get_data(as_text=True))), 2)
            self.assertEqual(len(names(c.get("/explore?category=education&page=2").get_data(as_text=True))), 1)

        edu = c.get("/explore?category=education").get_data(as_text=True)
        self.assertEqual(sorted(names(edu)), sorted(["인프런", "패스트캠퍼스", "K-MOOC"]))
        self.assertIn('aria-current="page">교육', edu)
        self.assertEqual(names(c.get("/explore?category=finance&q=토스").get_data(as_text=True)), ["토스뱅크"])
        self.assertEqual(names(c.get("/explore?q=docs.github").get_data(as_text=True)), ["GitHub Docs"])  # 도메인으로도
        both = c.get("/explore?category=education&q=bank").get_data(as_text=True)
        self.assertEqual(names(both), [])
        self.assertIn("교육 분야에서 ‘bank’에 맞는 사이트가 없습니다", both)
        self.assertIn("금융 분야에 조건에 맞는 사이트가 없습니다", c.get("/explore?category=finance&type=navigation").get_data(as_text=True))
        self.assertIn("‘없는사이트’에 맞는 사이트가 없습니다", c.get("/explore?q=없는사이트").get_data(as_text=True))
        self.assertIn("아직 공개된 진단이 없습니다", c.get("/explore?state=public").get_data(as_text=True))
        self.assertEqual(len(names(c.get("/explore?state=none&category=devtools").get_data(as_text=True))), 3)
        by_name = names(c.get("/explore?sort=name&category=public").get_data(as_text=True))
        self.assertEqual(by_name, sorted(by_name, key=str.lower))
        self.assertIn("category=public", c.get("/explore?q=gov&sort=name").get_data(as_text=True))  # 분야 링크가 검색·정렬을 유지
        self.assertIn("sort=name", c.get("/explore?q=gov&sort=name").get_data(as_text=True))

        site = c.get("/explore/inflearn.com").get_data(as_text=True)
        self.assertIn("운영팀 등록 정보", site)
        self.assertIn("진단해 볼 과제", site)
        self.assertIn("아직 이 사이트에 공개된 진단이 없습니다", site)
        self.assertIn("/diagnoses?url=https", site)  # 새 진단: 주소를 채운 진단 화면
        self.assertEqual(c.get("/explore/www.inflearn.com").status_code, 200)
        self.assertEqual(c.get("/explore/nothing.example").status_code, 404)

        with patch.object(community_hub, "explore_index", side_effect=RuntimeError("db down")):
            r = c.get("/explore")
        self.assertEqual(r.status_code, 503)
        self.assertIn('data-testid="explore-error"', r.get_data(as_text=True))

    def test_private_public_withdraw(self):
        owner, viewer = self.visitor(), self.visitor()
        did = self.owned_diagnosis(owner)
        for url in ("/explore", "/explore?q=dongyang", "/explore?state=public", "/explore?category=education"):
            page = viewer.get(url).get_data(as_text=True)
            self.assertNotIn("www.dongyang.ac.kr", names(page))  # 비공개: 목록·검색·집계 어디에도 없다
            self.assertNotIn("dongyang.ac.kr", page.replace('value="dongyang"', "").replace("q=dongyang", "").replace("‘dongyang’", ""))
        self.assertEqual(counts(viewer.get("/explore").get_data(as_text=True)), (18, 0))
        self.assertEqual(viewer.get("/explore/www.dongyang.ac.kr").status_code, 404)

        owner.post(f"/d/{did}/publish", data={"industry": "education", "pii_confirmed": "yes"})
        page = viewer.get("/explore").get_data(as_text=True)
        self.assertEqual(counts(page), (19, 1))
        self.assertIn('data-testid="explore-featured"', page)  # 실제 실행 기록·화면 증거가 있는 사례
        self.assertIn("자퇴 방법을 확인한다", page)
        self.assertIn(f"/d/{did}", page)
        self.assertIn("공개 진단의 과제", page)
        self.assertEqual(names(viewer.get("/explore?state=public").get_data(as_text=True)), ["www.dongyang.ac.kr"])
        self.assertEqual(names(viewer.get("/explore?category=education&state=public&q=dongyang").get_data(as_text=True)), ["www.dongyang.ac.kr"])
        detail = viewer.get("/explore/dongyang.ac.kr").get_data(as_text=True)
        self.assertIn("공개 소유자", detail)
        self.assertIn("공개 진단에서 생긴 사이트", detail)
        self.assertIn(f"/d/{did}/t/T-001", detail)  # 증거(과제 기록)로
        self.assertIn(f"/d/{did}#community", detail)  # 토론으로
        self.assertIn("사이트 전체에 대한 평가가 아닙니다", detail)
        self.assertEqual(viewer.get(f"/d/{did}").status_code, 200)
        self.assertEqual(viewer.get(f"/d/{did}/t/T-001").status_code, 200)

        owner.post(f"/d/{did}/withdraw")
        page = viewer.get("/explore").get_data(as_text=True)
        self.assertEqual(counts(page), (18, 0))
        self.assertNotIn("dongyang", page)
        self.assertNotIn('data-testid="explore-featured"', page)
        self.assertEqual(viewer.get("/explore/dongyang.ac.kr").status_code, 404)

    def test_legacy_industry_values(self):
        self.assertEqual(community_hub.rule_industry("docs.python.org"), "devtools")
        self.assertEqual(community_hub._report({"industry": "it", "findings": "[]", "problem_types": "", "status": "completed"})["industry"], "other")
        self.assertEqual(self.visitor().get("/explore?industry=education").status_code, 200)  # D-047 주소


if __name__ == "__main__":
    unittest.main()
