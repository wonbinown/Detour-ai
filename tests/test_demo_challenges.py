"""운영팀 데모 시드(D-066)와 화면 밖 클릭 거르기. 실제 Postgres(pgserver)와 실제 실행 기록(aws)을 쓴다. LLM 호출 없음."""
import json
import shutil
import unittest
from unittest.mock import patch

import pytest

from src import challenge, result_view
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres
from tests.test_challenge import RUN, SRC
from tools import build_demo_challenge as bdc

pytestmark = pytest.mark.unit
CID = "ch_demo_aws-ec2"
NOTE = "최종 화면에 EC2 소개가 보이고 성공 기준과 맞음"


@unittest.skipUnless((SRC / "path_runs" / RUN).exists(), "실제 실행 기록이 필요합니다")
class DemoSeedTest(PgLoginBase):
    def setUp(self):
        super().setUp()
        with challenge._db(self.root) as conn:
            for t in ("challenge_events", "challenge_metrics", "challenge_attempts", "mission_snapshots", "challenges"):
                conn.execute(f"DELETE FROM {t}")
            conn.commit()
        for sub in ("path_runs", "judgements", "friction_analysis"):
            if (SRC / sub / RUN).exists():
                shutil.copytree(SRC / sub / RUN, self.root / "data" / sub / RUN)
        self.seeds = self.root / "seeds"
        self.dir_patch = patch.object(challenge, "DEMO_DIR", self.seeds)
        self.dir_patch.start()
        challenge._seeded.clear()

    def tearDown(self):
        self.dir_patch.stop()
        challenge._seeded.clear()
        super().tearDown()

    def build(self, slug="aws-ec2"):
        return bdc.build(self.root, slug, RUN, "운영팀", NOTE, out_root=self.seeds)

    def test_seeded_demo_is_listed_and_playable_on_an_instance_without_the_run_files(self):
        self.build()
        shutil.rmtree(self.root / "data" / "path_runs" / RUN)  # 새 운영 인스턴스처럼: 실행 기록이 이 인스턴스에 없다(neon 모드)
        guest = self.visitor()
        listing = guest.get("/challenges").get_data(as_text=True)
        self.assertIn(f"/c/{CID}", listing)
        self.assertNotIn('data-testid="no-demo"', listing)
        intro = guest.get(f"/c/{CID}").get_data(as_text=True)
        self.assertIn('data-testid="ops-demo-note"', intro)
        self.assertIn("운영팀 데모", intro)
        aid = guest.post(f"/c/{CID}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        pages = challenge.get(self.root, CID)["snapshot"]["pages"]
        for i in range(len(pages)):
            img = guest.get(f"/c/{CID}/img/{i}?a={aid}")
            self.assertEqual(img.status_code, 200)
            self.assertEqual(img.data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(self.visitor().get(f"/c/{CID}/img/0?a={aid}").status_code, 404)  # 다른 사람의 시도로는 못 본다
        guest.post(f"/c/{CID}/a/{aid}/events", json={"events": [{"seq": 1, "cid": "g", "t_ms": 300, "kind": "give_up"}]})
        result = guest.get(f"/c/{CID}/a/{aid}").get_data(as_text=True)
        self.assertIn('data-testid="ops-demo-note"', result)
        self.assertNotIn("이 과제의 AI 진단 리포트", result)  # 사용자 진단이 없으니 링크도 없다
        ch = challenge.get(self.root, CID)
        self.assertEqual((ch["origin_kind"], ch["status"]), ("demo", "open"))
        self.assertTrue(challenge.ensure_source_public(self.root, ch))  # 공개 색인에 없어도 닫지 않는다

    def test_seed_is_inserted_once_and_a_removed_seed_closes(self):
        self.build()
        challenge.ensure_demo_seeds(self.root)
        challenge._seeded.clear()  # 다른 인스턴스가 같은 DB에 다시 넣으려 해도
        challenge.ensure_demo_seeds(self.root)
        with challenge._db(self.root) as conn:
            n = conn.execute("SELECT count(*) AS n FROM challenges WHERE id = ?", (CID,)).fetchone()["n"]
            a = conn.execute("SELECT count(*) AS n FROM challenge_attempts WHERE challenge_id = ?", (CID,)).fetchone()["n"]
        self.assertEqual((n, a), (1, 1))
        shutil.rmtree(self.seeds / "aws-ec2")
        challenge._seeded.clear()
        self.assertEqual(challenge.get(self.root, CID)["status"], "closed")

    def test_builder_needs_a_human_check_and_a_new_slug(self):
        with self.assertRaises(bdc.DemoBuildError):
            bdc.build(self.root, "aws-ec2", RUN, "운영팀", "짧음", out_root=self.seeds)
        self.build()
        with self.assertRaises(bdc.DemoBuildError):
            self.build()  # 같은 slug는 다시 쓰지 않는다
        f = self.seeds / "aws-ec2" / "demo.json"
        d = json.loads(f.read_text(encoding="utf-8"))
        d["verified"] = {}
        f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(challenge.demo_seeds(self.seeds), [])  # 사람 확인이 없으면 올리지 않는다

    def test_click_outside_the_saved_screen_blocks_challenge_and_demo(self):
        run = result_view.load_run(self.root, RUN)
        st = next(s for s in run["path_result"]["steps"] if s.get("action") == "click" and challenge._effect(s) in challenge.EFFECTIVE)
        self.assertIsNone(challenge.offscreen_click(self.root, run))
        f = self.root / "data" / "path_runs" / RUN / "steps" / f"step_{int(st['step_no']):03d}.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        for e in data["elements"]:
            if e.get("element_id") == st["element_id"]:
                e["bounding_box"]["y"] = 1910  # 2026-11-17 스타벅스 실행: 3단계 대상이 저장 화면(높이 800) 아래
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(challenge.offscreen_click(self.root, run), int(st["step_no"]))
        with self.assertRaises(bdc.DemoBuildError):
            self.build()
        diag = {"diagnosis_id": "D20261117T000000_abcdef", "status": "completed", "visibility": "community"}
        task = {"task_id": "T-001", "status": "done", "path_run_id": RUN}
        self.assertEqual(challenge.eligibility(self.root, diag, task)["reason"], "offscreen")

    def test_play_feedback_limits_load_failure_and_start_image(self):
        """D-067: 입력칸·검색은 제한으로 안내, 화면을 못 받은 시도는 집계 제외, 시작 화면만 공개 주소로."""
        self.assertEqual(challenge.limited_control({"role": "textbox"}), "text_input")
        self.assertEqual(challenge.limited_control({"role": "button", "text": "검색"}), "search")
        self.assertIsNone(challenge.limited_control({"role": "a", "text": "외환"}))
        self.build()
        guest = self.visitor()
        self.assertIn("chx-cards", guest.get("/challenges").get_data(as_text=True))
        make = guest.get("/challenges/new")
        self.assertEqual(make.status_code, 200)
        self.assertIn('data-testid="create-login"', make.get_data(as_text=True))  # 만들기는 로그인한 사람만(CHALLENGE-02 AC-5), 플레이는 누구나
        start = guest.get(f"/c/{CID}/start.png")
        self.assertEqual((start.status_code, start.data[:4]), (200, b"\x89PNG"))
        self.assertEqual(guest.get(f"/c/{CID}/img/1").status_code, 404)  # 다른 화면은 진행 중인 본인 시도로만
        aid = guest.post(f"/c/{CID}/start", data={"consent": "yes"}).headers["Location"].rsplit("/", 1)[1]
        r = guest.post(f"/c/{CID}/a/{aid}/events", json={"events": [{"seq": 1, "cid": "x", "t_ms": 0, "kind": "load_failed"}]})
        self.assertEqual(r.status_code, 200)
        a = challenge.get_attempt(self.root, aid)
        self.assertEqual((a["status"], a["void_reason"]), ("voided", "load_failed"))  # 시간 초과·포기로 세지 않는다
        self.assertIn("저장 화면을 불러오지 못해", guest.get(f"/c/{CID}/a/{aid}").get_data(as_text=True))
