"""CHALLENGE-02: 난이도·제한 시간, 직접 만들기(주소+과제 → AI 1회 → 확인 → 공개 → 챌린지), 여러 사람 비교(5명 이상), 단계별 비교, 목록 필터.
실제 Postgres(pgserver)와 실제 AI 성공 기록(AWS, 화면을 바꾼 클릭 3번)을 복제해 쓴다. 진단 엔진·LLM은 부르지 않는다."""
import json
import os
import secrets
import shutil
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from src import challenge, challenge_stats, community_hub, diagnosis
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres

pytestmark = pytest.mark.unit
SRC = Path(__file__).resolve().parents[1] / "data"
RUN = "20261031T144429529810Z_e9095804"  # aws.amazon.com, 판정 SUCCESS, 화면을 바꾼 클릭 3번 → 저장 화면 4장


def pages(n):
    """n장 저장 화면(마지막이 목적지). 화면마다 AI가 누른 곳(go)과 다른 요소 하나."""
    out = []
    for i in range(n):
        last = i == n - 1
        out.append({"step_no": i + 1, "shot": f"s{i}.png", "url": f"https://x.test/{i}",
                    "elements": [] if last else [{"id": f"o{i}", "role": "a", "href": "", "text": f"다른 메뉴 {i}", "box": [500, 10, 80, 20]}],
                    "go": None if last else {"id": f"g{i}", "href": "", "text": f"가는 길 {i}", "box": [10, 10, 80, 20]}})
    return out


class LevelTest(unittest.TestCase):
    def test_level_and_time_limit_from_screen_count(self):
        got = {n: (challenge.level_info({"pages": pages(n)})["key"], challenge.time_limit({"pages": pages(n)})) for n in (2, 3, 4, 5, 7)}
        self.assertEqual(got, {2: ("short", 60), 3: ("short", 60), 4: ("multi", 90), 5: ("long", 120), 7: ("long", 120)})
        self.assertEqual(challenge.time_limit({"pages": pages(5), "time_limit_s": 75}), 75)  # 만들 때 고정한 값이 우선
        self.assertEqual(challenge.time_limit({"pages": pages(2), "time_limit_s": 9999}), 60)  # 이상한 값은 무시

    def test_attempt_limit_follows_deadline(self):
        start = challenge._now()
        a = {"started_at": challenge._iso(start), "deadline_at": challenge._iso(start + timedelta(seconds=120 + challenge.DEADLINE_GRACE_S))}
        self.assertEqual(challenge.attempt_limit_s(a), 120)
        self.assertEqual(challenge.attempt_limit_s({"started_at": None}), challenge.PLAY_SECONDS)
        ev = [{"kind": "click", "t_ms": 1000, "path_relation": "on_ai_path"}, {"kind": "click", "t_ms": 100000, "path_relation": "on_ai_path"}]
        a["ended_at"] = challenge._iso(start + timedelta(seconds=101))
        self.assertEqual(challenge.human_metrics(a, ev)["time_check"], "ok")  # 120초 챌린지의 100초는 정상
        short = dict(a, deadline_at=challenge._iso(start + timedelta(seconds=60 + challenge.DEADLINE_GRACE_S)))
        self.assertEqual(challenge.human_metrics(short, ev)["time_check"], "failed")  # 60초 챌린지에서는 검증 실패

    def test_step_compare_and_replay(self):
        ch = {"snapshot": {"pages": pages(4)}}
        ev = [{"kind": "click", "t_ms": 2000, "path_relation": "unobserved", "element_ref": "o0"},
              {"kind": "click", "t_ms": 3000, "path_relation": "on_ai_path", "element_ref": "g0"},
              {"kind": "back", "t_ms": 4000},
              {"kind": "click", "t_ms": 5000, "path_relation": "on_ai_path", "element_ref": "g0"},
              {"kind": "click", "t_ms": 7000, "path_relation": "on_ai_path", "element_ref": "g1"},
              {"kind": "timeout", "t_ms": 9000}]
        rows = challenge_stats.step_compare(ch, ev)
        self.assertEqual([r["mine"] for r in rows], ["unobserved", "on_ai_path", None])
        self.assertEqual(rows[0]["mine_text"], "다른 메뉴 0")
        self.assertEqual((rows[0]["ms"], rows[1]["ms"], rows[1]["backs"]), (3000 + 1000, 1000 + 2000, 1))
        self.assertEqual((rows[2]["reached"], rows[2]["ms"]), (True, 2000))
        w = challenge_stats.replay(ev)
        self.assertEqual((w["far"], w["first_off"]["page"]), (2, 0))


class CrowdTest(PgLoginBase):
    def _challenge(self, n_pages=4):
        cid = f"ch_{secrets.token_hex(6)}"
        with challenge._db(self.root) as conn:
            conn.execute("INSERT INTO challenges VALUES (?, 'agent_first', 'user', 'D_x', 'T1', 'run', 'x.test', '과제', 'open', 'u:x', ?, NULL, NULL)",
                         (cid, challenge._iso(challenge._now())))
            conn.execute("INSERT INTO mission_snapshots VALUES (?, 1, ?, ?)", (cid, json.dumps({"pages": pages(n_pages)}), challenge._iso(challenge._now())))
            conn.commit()
        return challenge.get(self.root, cid)

    def _attempt(self, ch, who, reached, share=True, events=()):
        aid = f"at_{secrets.token_hex(8)}"
        now = challenge._iso(challenge._now())
        with challenge._db(self.root) as conn:
            conn.execute("INSERT INTO challenge_attempts (id, challenge_id, actor_kind, origin, participant, started_at, ended_at, status, result, "
                         "outcome_basis, client, capture_mode) VALUES (?, ?, 'human', 'live_play', ?, ?, ?, ?, ?, 'capture_destination', ?, 'capture')",
                         (aid, ch["id"], who, now, now, "finished" if reached else "expired", "reached" if reached else "timed_out",
                          json.dumps({"share_stats": share})))
            for i, e in enumerate(events, 1):
                conn.execute("INSERT INTO challenge_events VALUES (?, ?, ?, ?, ?, '1', 1, 1, ?, 'a', '', ?, ?)",
                             (aid, i, f"c{i}", e[0], now, e[2], e[1], e[3]))
            conn.execute("INSERT INTO challenge_metrics VALUES (?, 'human', ?)",
                         (aid, json.dumps({"human_interaction_time": 20000 if reached else None, "human_click_count": len(events)})))
            conn.commit()

    def test_crowd_hidden_below_five_people_and_shown_from_five(self):
        ch = self._challenge()
        good = [(1000, "on_ai_path", "g0", "click"), (2000, "on_ai_path", "g1", "click"), (3000, "on_ai_path", "g2", "click")]
        stuck = [(1000, "unobserved", "o0", "click")]
        for i in range(4):
            self._attempt(ch, f"u:p{i}", i % 2 == 0, events=good if i % 2 == 0 else stuck)
        self._attempt(ch, "u:nope", True, share=False, events=good)  # 동의하지 않은 시도는 세지 않는다
        st = challenge_stats.crowd(self.root, ch)
        self.assertEqual((st["people"], st["enough"]), (4, False))
        self.assertNotIn("funnel", st)
        self._attempt(ch, "u:p4", False, events=stuck)
        self._attempt(ch, "u:p0", True, events=good)  # 같은 참여자의 두 번째 시도는 세지 않는다(첫 시도만)
        st = challenge_stats.crowd(self.root, ch)
        self.assertEqual((st["people"], st["enough"], st["reached"], st["attempts"]), (5, True, 2, 5))
        self.assertEqual([f["count"] for f in st["funnel"]], [5, 2, 2, 2])  # 시간 초과(expired)도 분모에 든다
        self.assertEqual((st["split"]["page"], st["split"]["count"], st["split"]["top"][0]["text"]), (0, 3, "다른 메뉴 0"))
        self.assertEqual(st["median_time_ms"], 20000)
        from flask import render_template

        from src import web_app
        with web_app.app.test_request_context("/"):  # 5명 이상일 때의 칸이 그려진다(단계별 통과·갈림길·내 위치)
            page = render_template("_challenge_crowd.html", crowd=st, my_far=1)
        self.assertIn('class="me"', page)
        self.assertIn("chx-funnel", page)
        self.assertIn("2번째 화면", page)
        self.assertIn('data-testid="crowd-split"', page)


@unittest.skipUnless((SRC / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
class CreateWizardTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        self.more = patch.dict(os.environ, {"DETOUR_LLM_PROVIDER": "fake"})
        self.more.start()
        with community_hub._db(self.root) as conn:
            conn.execute("DELETE FROM hub_reports")
            conn.commit()
        for sub in ("path_runs", "judgements", "friction_analysis"):
            if (SRC / sub / RUN).exists():
                shutil.copytree(SRC / sub / RUN, self.root / "data" / sub / RUN)

    def tearDown(self):
        self.more.stop()
        super().tearDown()

    def member(self):
        c = self.visitor()
        c.post("/auth/signup", data={"email": f"mk-{secrets.token_hex(4)}@example.com", "password": "password123", "name": "만든이"})
        return c

    def test_guest_and_stranger_cannot_build(self):
        guest = self.visitor()
        r = guest.post("/challenges/new", data={"url": "https://aws.amazon.com/", "goal": "무료로 서버를 써 보는 방법 안내를 찾는다"})
        self.assertIn("/auth/login", r.headers["Location"])
        owner, stranger = self.member(), self.member()
        r = owner.post("/challenges/new", data={"url": "https://aws.amazon.com/", "goal": "무료로 서버를 써 보는 방법 안내를 찾는다"})
        did = r.headers["Location"].rstrip("/").rsplit("/", 1)[1]
        self.assertEqual(stranger.get(f"/challenges/new/{did}").status_code, 404)
        self.assertEqual(owner.get(f"/challenges/new/{did}").status_code, 200)
        self.assertEqual(owner.post("/challenges/new", data={"url": "https://aws.amazon.com/", "goal": "짧음"}).status_code, 400)

    def test_build_flow_observe_run_publish_create(self):
        owner = self.member()
        r = owner.post("/challenges/new", data={"url": "https://aws.amazon.com/", "goal": "ec2를 해보고 싶다 — 무료 사용 안내 화면까지 간다",
                                               "title": "AWS 무료로 서버 써 보기", "blurb": "메뉴가 많은 클라우드 첫 화면"})
        self.assertEqual(r.status_code, 303)
        did = r.headers["Location"].rstrip("/").rsplit("/", 1)[1]
        store = self.store()
        d = store.load(did)
        self.assertEqual((d["status"], d["challenge_draft"]["title"], [t["task_id"] for t in d["tasks"]]), ("preparing", "AWS 무료로 서버 써 보기", ["U-001"]))
        self.assertIn('data-testid="build-live"', owner.get(f"/challenges/new/{did}").get_data(as_text=True))
        # 관찰 끝 → 실행 시작(과제 검토 화면 없이 입력한 과제 하나만)
        store.update(did, lambda x: x.update(status="ready", stage=None, observation_run_id="obs_x"))
        self.assertTrue(owner.get(f"/challenges/new/{did}/state").get_json()["auto_run"])
        owner.post(f"/challenges/new/{did}/run", headers={"Accept": "application/json"})
        d = store.load(did)
        self.assertEqual((d["status"], d["tasks"][0]["status"]), ("queued", "queued"))
        # 수행 끝(실제 AWS 성공 기록) → 조건 확인 → 공개 확인 → 챌린지
        store.update(did, lambda x: (x.update(status="completed"), x["tasks"][0].update(status="done", path_run_id=RUN)))
        page = owner.get(f"/challenges/new/{did}").get_data(as_text=True)
        self.assertIn('data-testid="build-ready"', page)
        self.assertIn("여러 단계", page)  # 화면 3번 넘김 → L2, 90초
        self.assertIn("90초", page)
        r = owner.post(f"/challenges/new/{did}/finish", data={"industry": "devtools"})  # 개인정보 확인 없이는 공개하지 않는다
        self.assertIsNone(store.load(did)["challenge_draft"]["challenge_id"])
        owner.post(f"/challenges/new/{did}/finish", data={"industry": "devtools", "pii_confirmed": "yes"})
        cid = store.load(did)["challenge_draft"]["challenge_id"]
        ch = challenge.get(self.root, cid)
        self.assertEqual((ch["snapshot"]["title"], ch["snapshot"]["time_limit_s"], challenge.display_title(ch)), ("AWS 무료로 서버 써 보기", 90, "AWS 무료로 서버 써 보기"))
        self.assertIn('data-testid="build-done"', owner.get(f"/challenges/new/{did}").get_data(as_text=True))
        listing = self.visitor().get("/challenges?level=multi").get_data(as_text=True)
        self.assertIn("AWS 무료로 서버 써 보기", listing)
        self.assertIn("메뉴가 많은 클라우드 첫 화면", listing)
        self.assertNotIn("AWS 무료로 서버 써 보기", self.visitor().get("/challenges?level=long").get_data(as_text=True))
        intro = self.visitor().get(f"/c/{cid}").get_data(as_text=True)
        self.assertIn('data-testid="crowd-locked"', intro)  # 참여자 5명 전에는 숫자를 숨긴다
        self.assertIn("제한 <b>90초</b>", intro)
        # 플레이 마감도 90초(+미리 받기 여유)
        guest = self.visitor()
        aid = guest.post(f"/c/{cid}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        self.assertEqual(round(challenge.attempt_limit_s(challenge.get_attempt(self.root, aid))), 90)
        self.assertIn('data-seconds="90"', guest.get(f"/c/{cid}/play/{aid}").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
