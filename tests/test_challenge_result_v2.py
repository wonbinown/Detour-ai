"""D-092 결과 화면: 나 vs AI 두 칸, 규칙 요약, 화면마다 누른 곳(와 본 화면만), 다음 챌린지.
실제 Postgres(pgserver)와 저장소의 운영팀 데모 시드(건보공단 영유아 건강검진, 화면 4장)만 쓴다. LLM·브라우저 없음."""
from datetime import timedelta

import pytest

from src import challenge, challenge_stats
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401

pytestmark = pytest.mark.unit
CID = "ch_demo_nhis-infant-checkup-2611"


def center(box):
    x, y, w, h = box
    return round(x + w / 2), round(y + h / 2)


class ResultV2Test(PgLoginBase):
    def setUp(self):
        super().setUp()
        with challenge._db(self.root) as conn:
            for t in ("challenge_events", "challenge_metrics", "challenge_attempts", "mission_snapshots", "challenges"):
                conn.execute(f"DELETE FROM {t}")
            conn.commit()
        challenge._ready.clear()
        challenge._seeded.clear()
        challenge.list_cards(self.root)  # 데모 시드 넣기
        self.guest = self.visitor()
        self.aid = self.guest.post(f"/c/{CID}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        self.go = [center(p["go"]["box"]) for p in challenge.get(self.root, CID)["snapshot"]["pages"][:-1]]

    def age(self, seconds):
        a = challenge.get_attempt(self.root, self.aid)
        with challenge._db(self.root) as conn:
            conn.execute("UPDATE challenge_attempts SET started_at = ?, deadline_at = ? WHERE id = ?",
                         (challenge._iso(challenge._parse(a["started_at"]) - timedelta(seconds=seconds)),
                          challenge._iso(challenge._parse(a["deadline_at"]) - timedelta(seconds=seconds)), self.aid))
            conn.commit()

    def post(self, *events):
        return self.guest.post(f"/c/{CID}/a/{self.aid}/events", json={"events": list(events)})

    def click(self, seq, t, xy):
        return {"seq": seq, "cid": f"c{seq}", "t_ms": t, "kind": "click", "x": xy[0], "y": xy[1]}

    def test_reached_result_shows_vs_insights_screens_and_next(self):
        self.age(20)
        g1, g2, g3 = self.go
        r = self.post(self.click(1, 2000, (700, 420)), self.click(2, 4000, g1), self.click(3, 5000, g1),  # 같은 자리 두 번(2·3)
                      {"seq": 4, "cid": "b4", "t_ms": 6000, "kind": "back"}, self.click(5, 7000, g1),
                      self.click(6, 9000, g2), self.click(7, 12000, g3))
        self.assertEqual(r.get_json()["result"], "reached", r.get_data(as_text=True))
        html = self.guest.get(f"/c/{CID}/a/{self.aid}").get_data(as_text=True)
        for marker in ('data-testid="result-summary"', 'data-testid="human-result"', 'data-testid="ai-time"', 'data-testid="insights"',
                       'data-testid="screens"', 'data-testid="next-challenge"', "1번째 화면에서 처음 갈렸습니다", "이전 화면으로 1번", 'data-kind="result"'):
            self.assertIn(marker, html)
        self.assertIn("rs-pin ai", html)
        self.assertNotIn(f"/c/{CID}/img/3", html)  # 목적지 화면은 겹쳐 보기에 넣지 않는다
        self.assertNotIn("data-testid=\"first-click\"", html)  # 시작 화면 점은 겹쳐 보기로 대신한다
        # 끝난 본인 시도: 와 본 화면은 볼 수 있다. 남의 시도로는 못 본다
        self.assertEqual(self.guest.get(f"/c/{CID}/img/2?a={self.aid}").status_code, 200)
        self.assertEqual(self.visitor().get(f"/c/{CID}/img/0?a={self.aid}").status_code, 404)

    def test_unreached_screens_stay_hidden_after_finish(self):
        self.age(10)
        self.post(self.click(1, 2000, (700, 420)), {"seq": 2, "cid": "g", "t_ms": 3000, "kind": "give_up"})
        self.assertEqual(self.guest.get(f"/c/{CID}/img/0?a={self.aid}").status_code, 200)
        self.assertEqual(self.guest.get(f"/c/{CID}/img/1?a={self.aid}").status_code, 404)  # 가 보지 못한 화면(정답 쪽)은 안 보여 준다
        html = self.guest.get(f"/c/{CID}/a/{self.aid}").get_data(as_text=True)
        self.assertEqual(html.count('class="rs-shot"'), 1)

    def test_next_challenge_skips_played_ones(self):
        self.age(10)
        self.post({"seq": 1, "cid": "g", "t_ms": 3000, "kind": "give_up"})
        nxt = self.guest.get(f"/c/{CID}/a/{self.aid}").get_data(as_text=True).split('data-testid="next-challenge"')[0].rsplit("href=", 1)[1]
        self.assertNotIn(CID, nxt)


def test_screens_merge_repeat_clicks_and_hide_unreached():
    ch = {"snapshot": {"viewport": {"width": 1000, "height": 500}, "pages": [
        {"step_no": 1, "go": {"box": [90, 40, 20, 20], "text": "열기"}}, {"step_no": 2, "go": {"box": [0, 0, 10, 10], "text": "다음"}},
        {"step_no": 3}]}}
    ev = [{"kind": "click", "x": 100, "y": 50, "page_ref": "1", "path_relation": "on_ai_path"},
          {"kind": "click", "x": 101, "y": 51, "page_ref": "1", "path_relation": "on_ai_path"},
          {"kind": "click", "x": 900, "y": 450, "page_ref": "1", "path_relation": "non_interactive"}]
    s = challenge_stats.screens(ch, ev, far=0)
    assert len(s) == 1  # 와 본 화면(0)만
    assert s[0]["ai"] == {"left": 10.0, "top": 10.0, "text": "열기"}
    assert [p["n"] for p in s[0]["mine"]] == ["1·2", "3"]
    assert s[0]["ratio"] == 50.0


def test_insights_rules_use_only_real_values():
    rows = [{"no": 1, "ai_text": "열기", "mine": "on_ai_path", "mine_text": None, "ms": 2000, "backs": 0, "reached": True},
            {"no": 2, "ai_text": "다음", "mine": "on_ai_path", "mine_text": None, "ms": 5000, "backs": 0, "reached": True}]
    out = challenge_stats.insights(rows, {}, "reached")
    assert out == ["모든 화면에서 처음 누른 곳이 AI와 같았습니다.", "가장 오래 머문 화면은 2번째(5.0초)입니다."]
    rows[1].update(mine="unobserved", mine_text="공지사항", backs=2)
    out = challenge_stats.insights(rows, {"overtime": {"extra_ms": 4200}}, "reached_overtime")
    assert out[0] == "2번째 화면에서 처음 갈렸습니다. AI는 ‘다음’, 나는 ‘공지사항’부터 눌렀습니다."
    assert "이전 화면으로 2번 돌아갔습니다." in out and len(out) == 3
    assert challenge_stats.insights([], {}, None) == []
