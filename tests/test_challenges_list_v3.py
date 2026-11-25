"""D-086 챌린지 목록: 만들기 진입점 하나, 대표 챌린지 무대, 분야 칩, 카드의 내 기록, 아무거나 도전, 사이드바 맨 위.
실제 Postgres(pgserver)와 저장소에 들어 있는 운영팀 데모 시드만 쓴다(LLM·브라우저 없음)."""
import re
import unittest

import pytest

from src import challenge
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres

pytestmark = pytest.mark.unit


class ChallengeListV3Test(PgLoginBase):
    def setUp(self):
        super().setUp()
        with challenge._db(self.root) as conn:
            for t in ("challenge_events", "challenge_metrics", "challenge_attempts", "mission_snapshots", "challenges"):
                conn.execute(f"DELETE FROM {t}")
            conn.commit()
        challenge._ready.clear()
        challenge._seeded.clear()  # 표를 비웠으니 데모 시드를 다시 넣게 한다

    def test_one_make_entry_featured_stage_and_no_empty_user_section(self):
        html = self.visitor().get("/challenges").get_data(as_text=True)
        self.assertEqual(html.count('href="/challenges/new/screens"'), 1)  # '챌린지 만들기'는 오른쪽 위 하나
        for gone in ('data-testid="make-band"', 'data-testid="no-user-challenge"', 'data-testid="how-compare"', 'data-testid="challenge-stats"', "운영팀 데모"):
            self.assertNotIn(gone, html)
        self.assertIn('data-testid="featured-challenge"', html)
        self.assertIn('data-testid="featured-cta"', html)
        self.assertIn('data-testid="random-challenge"', html)
        self.assertIn("도전 전", html)  # 아직 안 해 본 챌린지는 0초가 아니라 '도전 전'
        self.assertNotIn("0.0초", html)
        # 대표 챌린지는 아래 목록에 다시 나오지 않는다
        feat = re.search(r'data-testid="featured-cta" href="(/c/[^"]+)"|href="(/c/[^"]+)" data-testid="featured-cta"', html)
        href = feat.group(1) or feat.group(2)
        self.assertEqual(html.count(f'href="{href}"'), 1)

    def test_category_chips_only_for_existing_categories_and_filter(self):
        html = self.visitor().get("/challenges").get_data(as_text=True)
        chips = re.search(r'data-testid="cat-filter">(.*?)</nav>', html, re.S).group(1)
        self.assertIn("금융", chips)
        self.assertNotIn("개발자 도구", chips)  # 시드에 없는 분야 칩은 보이지 않는다
        fin = self.visitor().get("/challenges?cat=finance").get_data(as_text=True)
        self.assertIn("finlife.fss.or.kr", fin)
        self.assertNotIn("nhis.or.kr", fin)

    def test_card_shows_my_record_and_random_skips_finished(self):
        guest = self.visitor()
        before = guest.get("/challenges").get_data(as_text=True)
        feat = re.search(r'href="/c/([^"]+)" data-testid="featured-cta"', before).group(1)
        cid = next(c["id"] for c in challenge.list_cards(self.root) if c["id"] != feat and c["mode"] == "agent_first")
        aid = guest.post(f"/c/{cid}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        guest.post(f"/c/{cid}/a/{aid}/events", json={"events": [{"seq": 1, "cid": "g", "t_ms": 300, "kind": "give_up"}]})
        html = guest.get("/challenges").get_data(as_text=True)
        card = html[html.index(f'href="/c/{cid}"') - 400: html.index(f'href="/c/{cid}"')]
        self.assertIn('data-played="1"', card)  # 내가 해 본 카드
        self.assertIn("미완료", html)  # 포기는 '미완료'(시간을 지어내지 않는다)
        self.assertIn("다시 도전하기", html)
        self.assertNotIn('data-played="1"', self.visitor().get("/challenges").get_data(as_text=True))  # 다른 사람에게는 안 보인다
        for _ in range(12):  # 아직 안 한 챌린지가 있으면 끝낸 것은 고르지 않는다
            r = guest.get("/challenges/random")
            self.assertEqual(r.status_code, 302)
            self.assertNotEqual(r.headers["Location"].rsplit("/", 1)[1], cid)
        self.assertEqual(self.visitor().get("/challenges/random").status_code, 302)

    def test_sidebar_puts_challenge_first(self):
        html = self.visitor().get("/challenges/mine").get_data(as_text=True)
        if '<aside class="sidebar"' in html:
            aside = html[html.index('<aside class="sidebar"'):]
            self.assertLess(aside.index('data-testid="nav-play"'), aside.index("side-new") if "side-new" in aside else len(aside))
            self.assertLess(aside.index('data-testid="nav-play"'), aside.index('aria-label="둘러보기"'))


if __name__ == "__main__":
    unittest.main()
