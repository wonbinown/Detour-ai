"""D-087 사이트 탐색 화면 구성 규칙: 실제 기록만, 차단과 시작 실패를 섞지 않음, '헤맨 순간'은 실제 흔적에서만."""
import unittest
from datetime import date

import pytest

from src import explore_view as ev, ops_diagnoses

pytestmark = pytest.mark.unit


class ExploreViewTest(unittest.TestCase):
    def test_access_state_separates_blocked_from_start_failure(self):
        blocked = ev.access_state({"skipped": "자동 브라우저 접속을 거부함(HTTP 403, 2026-11-23 국내망)"})
        self.assertEqual(blocked["kind"], "blocked")
        self.assertIn("사용성 평가가 아닙니다", blocked["text"])
        self.assertNotIn("403", blocked["text"])  # 기술 원문은 자세히 보기에만
        self.assertIn("403", blocked["detail"])
        start = ev.access_state({"skipped": "첫 화면 팝업이 주 메뉴를 가려 관찰 기록에 메뉴가 잡히지 않음(2026-11-24 국내망 관찰)"})
        self.assertEqual(start["kind"], "start_failed")
        self.assertNotIn("국내망", start["text"])
        self.assertIsNone(ev.access_state({"tasks": [{"goal": "x"}], "skipped": "무시"}))
        self.assertIsNone(ev.access_state(None))

    def test_stuck_tag_only_from_real_traces(self):
        self.assertEqual(ev.task_tag({"kind": "reached", "clicks": 3, "path": ["‘매장안내’ 클릭", "‘매장안내’ 클릭 (변화 미관측)"]}), "AI도 헤맨 순간")
        self.assertEqual(ev.task_tag({"kind": "undetermined", "clicks": 1, "path": ["‘베스트’ 클릭"]}), "AI가 찾아간 길")  # 판정 불가 ≠ 헤맴
        self.assertEqual(ev.task_tag({"kind": "reached", "clicks": 1, "path": ["‘상품’ 클릭"]}), "한 번에 찾은 길")
        self.assertEqual(ev.task_tag({"kind": "not_reached", "clicks": 5, "path": []}), "AI도 헤맨 순간")

    def test_stories_use_only_verified_tasks_with_screens_and_rotate_daily(self):
        sites = [{"key": k, "name": k, "ops": rec} for k, rec in ops_diagnoses.load_all().items()]
        a = ev.stories(sites, today=date(2026, 11, 26))
        b = ev.stories(sites, today=date(2026, 11, 27))
        self.assertTrue(a)
        for st in a + b:
            self.assertTrue(st["task"]["final_img"])
            self.assertTrue(st["task"]["verified"]["by"])  # load_all이 사람이 확인한 과제만 남긴다
        self.assertEqual(len({s["tag"] for s in a}), len(a))  # 종류가 겹치지 않게
        self.assertEqual(ev.stories([]), [])

    def test_route_draws_real_clicks_only(self):
        r = ev.route({"kind": "reached", "path": ["‘매장안내’ 클릭", "‘매장안내’ 클릭 (변화 미관측)", "‘매장안내’ 클릭", "여기서 목표를 이룰 수 있다고 판단"]})
        self.assertEqual([s["k"] for s in r], ["start", "click", "same", "again", "end-reached"])  # 판단 문장은 정거장이 아니다
        g = ev.route({"kind": "reached", "path": ["‘Auth’ 클릭", "‘React’ 클릭 (안전 정책이 차단)"]})
        self.assertEqual(g[2]["k"], "guard")  # DETOUR가 안전을 위해 누르지 않은 것 — 사이트 문제로 그리지 않는다
        long = ev.route({"kind": "not_reached", "path": [f"‘메뉴{i}’ 클릭" for i in range(8)]})
        self.assertIn("more", [s["k"] for s in long])
        self.assertEqual(long[-1]["label"], "도착 못 함")
        self.assertLessEqual(len(long), 7)

    def test_purposes_come_from_real_text(self):
        self.assertIn("return", ev.purposes_of("교보문고 반품 택배비 2,500원은 FAQ 속에"))
        self.assertIn("support", ev.purposes_of("고객센터 위치 찾기"))
        self.assertEqual(ev.purposes_of(""), [])
        self.assertEqual(ev.first_post_image("본문\n![캡션](/static/posts/a/01.jpg)\n"), "/static/posts/a/01.jpg")
        self.assertIsNone(ev.first_post_image("그림 없음"))


if __name__ == "__main__":
    unittest.main()
