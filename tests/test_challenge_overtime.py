"""D-088 연장전: 제한 시간이 끝난 뒤에만 시작할 수 있고, 연장전 도착은 'reached_overtime'으로 제한 시간 안 기록과 따로 남는다.
실제 Postgres(pgserver)와 저장소의 운영팀 데모 시드(카카오뱅크 해외송금 FAQ, 화면 2장)만 쓴다. LLM·브라우저 없음."""
from datetime import timedelta

import pytest

from src import challenge
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401

pytestmark = pytest.mark.unit
CID = "ch_demo_kakaobank-remit-faq-2611"


def center(box):
    x, y, w, h = box
    return round(x + w / 2), round(y + h / 2)


class OvertimeTest(PgLoginBase):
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
        self.go = center(challenge.get(self.root, CID)["snapshot"]["pages"][0]["go"]["box"])

    def age(self, seconds):
        """시도를 seconds초 전에 시작한 것처럼 옮긴다(시작·마감 둘 다)."""
        a = challenge.get_attempt(self.root, self.aid)
        start = challenge._parse(a["started_at"]) - timedelta(seconds=seconds)
        end = challenge._parse(a["deadline_at"]) - timedelta(seconds=seconds)
        with challenge._db(self.root) as conn:
            conn.execute("UPDATE challenge_attempts SET started_at = ?, deadline_at = ? WHERE id = ?", (challenge._iso(start), challenge._iso(end), self.aid))
            conn.commit()

    def post(self, *events):
        return self.guest.post(f"/c/{CID}/a/{self.aid}/events", json={"events": list(events)})

    def test_overtime_cannot_start_early(self):
        self.age(5)
        self.post({"seq": 1, "cid": "o1", "t_ms": 4000, "kind": "overtime"})
        self.assertFalse(challenge.in_overtime(self.root, self.aid))  # 제한 시간 전에는 받지 않는다

    def test_reached_in_overtime_is_separate_and_after_deadline_still_accepted(self):
        self.age(65)  # 제한 60초가 끝난 직후 '계속 찾아보기'
        self.post({"seq": 1, "cid": "o1", "t_ms": 61000, "kind": "overtime"})
        self.assertTrue(challenge.in_overtime(self.root, self.aid))
        self.age(30)  # 95초: 마감(60초 + 미리 받기 여유 20초)이 지났지만 연장전이라 계속 받는다
        r = self.post({"seq": 2, "cid": "c1", "t_ms": 83000, "kind": "click", "x": self.go[0], "y": self.go[1]})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        j = r.get_json()
        self.assertTrue(j["ended"])
        self.assertEqual(j["result"], "reached_overtime")
        a = challenge.get_attempt(self.root, self.aid)
        self.assertIsNone(a["metrics"]["human_interaction_time"])  # 공식 시간에는 넣지 않는다
        self.assertEqual(a["metrics"]["overtime"], {"total_ms": 83000, "extra_ms": 23000})
        self.assertEqual(a["metrics"]["time_check"], "overtime")
        mine = challenge.my_latest(self.root, a["participant"])[CID]
        self.assertFalse(mine["reached"])  # 카드의 '도착 ✓'(제한 시간 안)과 섞이지 않는다
        self.assertEqual(mine["overtime_ms"], 83000)
        html = self.guest.get(f"/c/{CID}/a/{self.aid}").get_data(as_text=True)
        self.assertIn("연장전에 도착", html)
        self.assertIn('data-testid="overtime-time"', html)

    def test_overtime_expires_after_extra_time(self):
        self.age(65)
        self.post({"seq": 1, "cid": "o1", "t_ms": 61000, "kind": "overtime"})
        self.age(challenge.OVERTIME_S + 30)
        r = self.post({"seq": 2, "cid": "c1", "t_ms": 300000, "kind": "click", "x": self.go[0], "y": self.go[1]})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(challenge.get_attempt(self.root, self.aid)["result"], "timed_out")

    def test_plain_timeout_without_overtime_unchanged(self):
        self.age(61)
        r = self.post({"seq": 1, "cid": "t1", "t_ms": 60100, "kind": "timeout"}).get_json()
        self.assertEqual(r["result"], "timed_out")
