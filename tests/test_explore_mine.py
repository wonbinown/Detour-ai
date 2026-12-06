"""사이트 탐색의 '내 진단'(D-070): 진단한 사람에게는 탐색 카드·사이트 페이지에 자기 기록이 보이고, 다른 방문자에게는 보이지 않는다.
실제 Postgres(pgserver) + 로그인 선택 모드(비로그인 방문자는 브라우저 공간). LLM 호출 없음."""
import pytest

from src import diagnosis
from tests.test_accounts_pg import PgLoginBase, setUpModule, tearDownModule  # noqa: F401 — 같은 내장 Postgres
from tests.test_diagnosis_flow import write_run

pytestmark = pytest.mark.unit


class ExploreMineTest(PgLoginBase):
    def diagnose(self, client, url):
        r = client.post("/diagnoses", data={"url": url})
        did = (r.headers.get("Location") or "").rstrip("/").rsplit("/", 1)[-1]
        write_run(self.root, f"P{did[-6:]}", verdict="SUCCESS", clicks=2)
        store = diagnosis.runtime(self.root)[0]
        store.update(did, lambda d: d.update(status="completed", tasks=[
            {"task_id": "T-001", "goal": "강좌 목록을 확인한다.", "status": "done", "enabled": True, "path_run_id": f"P{did[-6:]}"}]))
        return did

    def test_my_diagnosis_shows_on_explore_only_for_me_and_unregistered_site_opens(self):
        me, other = self.visitor(), self.visitor()
        with patch_safe():
            did = self.diagnose(me, "https://www.kmooc.kr/")
            self.diagnose(me, "https://unregistered-site.example/")
        page = me.get("/explore").get_data(as_text=True)
        self.assertIn('data-testid="explore-mine"', page)
        self.assertIn("kmooc.kr", page)
        self.assertIn("unregistered-site.example", page)
        self.assertIn("과제 1개 중 성공 기준 충족 1개", page)
        self.assertNotIn('data-testid="explore-mine"', other.get("/explore").get_data(as_text=True))  # 다른 방문자에게는 없다

        site = me.get("/explore/kmooc.kr").get_data(as_text=True)
        self.assertIn('data-testid="site-mine"', site)
        self.assertIn("강좌 목록을 확인한다.", site)
        self.assertIn(f"/d/{did}#community", site)  # 비공개면 공개하러 가는 길
        self.assertNotIn('data-testid="site-mine"', other.get("/explore/kmooc.kr").get_data(as_text=True))

        self.assertEqual(me.get("/explore/unregistered-site.example").status_code, 200)  # 등록 전 사이트도 내 기록이 있으면 열린다
        self.assertEqual(other.get("/explore/unregistered-site.example").status_code, 404)

        report = me.get(f"/d/{did}").get_data(as_text=True)
        self.assertIn('data-testid="publish-cta"', report)


def patch_safe():
    from unittest.mock import patch

    return patch("src.web_app._unsafe_url_reason", lambda url: None)
