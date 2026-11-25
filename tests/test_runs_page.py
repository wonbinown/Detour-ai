"""D-050 과제 기록: 판정·실행 상태·사람 검토를 나누고, 검토 안내는 건수+필터 하나(목록 중복 없음).
접속 차단·실행 오류는 사이트 실패로 보이지 않고, 근거 없는 예전 기록에 원인을 만들지 않는다."""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from src import diagnosis, result_view, reviews, web_app

pytestmark = pytest.mark.unit


def write(root: Path, pid: str, *, verdict="SUCCESS", status="success", steps=2, criteria=(), final_url="https://s.example/end",
          fetch_failures=0, llm_fail=False, judged=True, task="요금표를 찾는다", start="https://s.example/", model="gpt-test"):
    st = [{"step_no": i + 1, "url": f"{start}{i}", "title": f"p{i}", "action": "click", "element_text": f"메뉴{i}",
           "outcome": {"action_effect": "navigation"}} for i in range(steps - 1)]
    if llm_fail:
        st.append({"step_no": steps, "url": start, "title": "", "action": None, "reason": "LLM 호출 실패: 키 없음"})
    else:
        st.append({"step_no": steps, "url": final_url, "title": "end", "action": "finish_success"})
    d = root / "data" / "path_runs" / pid
    d.mkdir(parents=True)
    (d / "path_result.json").write_text(json.dumps({
        "path_run_id": pid, "task": task, "start_url": start, "status": status, "success": status == "success",
        "steps": st, "total_steps": len(st), "model": model, "started_at": pid[:4] + "-" + pid[4:6] + "-" + pid[6:8] + "T10:00:00",
        "final_state": {"url": final_url, "captured": True}, "safety": {"network_guard": {"fetch_failures": fetch_failures}},
        "stop_reason": "에이전트가 스스로 쓴 문장(목록에 내지 않는다)"}), encoding="utf-8")
    if judged:
        j = root / "data" / "judgements" / pid
        j.mkdir(parents=True)
        (j / "judgement.json").write_text(json.dumps({"judgement": {
            "verdict": verdict, "notes": [], "criteria_results": [{"criterion": c, "met": m} for c, m in criteria]}}), encoding="utf-8")


def names(page: str) -> list:
    return re.findall(r'<span class="rl-goal">([^<]+)</span>', page)


class RunsPageTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="runs_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        p = patch("src.web_app.PROJECT_ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.c = web_app.app.test_client()
        write(self.root, "20261101T000000Z_ok", criteria=[("요금표가 보인다", "yes")], task="요금표를 찾는다")
        write(self.root, "20261102T000000Z_fail", verdict="FAILURE", status="finished_failure", steps=3,
              criteria=[("환불 규정이 보인다", "no")], task="환불 규정을 찾는다")
        write(self.root, "20261103T000000Z_unc", verdict="INDETERMINATE", criteria=[("신청 서류가 보인다", "unclear")], task="신청 서류를 찾는다")
        # 브라우저 오류 화면에서 멈춤 + 저장된 판정은 FAILURE → 접속 차단 · 판정 불가(사이트 UX 실패로 보이지 않음)
        write(self.root, "20261104T000000Z_blk", verdict="FAILURE", status="finished_failure", steps=5,
              final_url="chrome-error://chromewebdata/", task="배송비를 확인한다", start="https://shop.example/")
        write(self.root, "20261105T000000Z_err", verdict="NONE", status="error", steps=1, llm_fail=True, judged=False, task="이용 규칙을 찾는다")
        write(self.root, "20261106T000000Z_old", status="success", steps=1, judged=False, task="예전 과제")  # 1단계여도 차단으로 추정하지 않음

    def test_three_axes_and_summaries(self):
        page = self.c.get("/runs").get_data(as_text=True)
        self.assertIn("접속 차단 · 성공·실패 판정 안 함", page)
        self.assertIn("실행 오류 · 성공·실패 판정 안 함", page)
        self.assertIn("사이트 화면이 열리지 않아", page)
        self.assertIn("DETOUR의 AI 호출이 실패해 1단계에서 멈췄습니다. 사이트 문제가 아닙니다.", page)
        self.assertIn("성공 기준 ‘요금표가 보인다’을 도착 화면에서 확인했습니다.", page)
        self.assertIn("성공 기준 ‘환불 규정이 보인다’은 확인하지 못했습니다.", page)
        self.assertIn("‘신청 서류가 보인다’을 화면 근거로 확인할 수 없어", page)
        self.assertIn("독립 판정 기록이 없습니다(에이전트: 완료를 선언함, 1단계). 판정 근거 확인 필요.", page)
        self.assertNotIn("에이전트가 스스로 쓴 문장", page)  # 에이전트 자기 판단은 목록에 내지 않는다
        rows = {r["path_run_id"]: r for r in result_view.list_runs(self.root)}
        self.assertEqual((rows["20261104T000000Z_blk"]["verdict_kind"], rows["20261104T000000Z_blk"]["exec_kind"]), ("unjudgeable", "access_blocked"))
        self.assertEqual((rows["20261106T000000Z_old"]["verdict_kind"], rows["20261106T000000Z_old"]["exec_kind"]), ("unknown", "completed"))
        self.assertEqual(json.loads((self.root / "data/judgements/20261104T000000Z_blk/judgement.json").read_text())["judgement"]["verdict"],
                         "FAILURE")  # 저장된 판정은 그대로

    def test_access_block_is_not_a_site_failure(self):
        failed = names(self.c.get("/runs?verdict=not_reached").get_data(as_text=True))
        self.assertEqual(failed, ["환불 규정을 찾는다"])
        self.assertEqual(sorted(names(self.c.get("/runs?verdict=unjudgeable").get_data(as_text=True))), ["배송비를 확인한다", "이용 규칙을 찾는다"])
        self.assertEqual(names(self.c.get("/runs?exec=access_blocked").get_data(as_text=True)), ["배송비를 확인한다"])

    def test_review_notice_is_count_plus_filter_not_a_second_list(self):
        page = self.c.get("/runs").get_data(as_text=True)
        notice = page[page.index('data-testid="run-attention"'):page.index("</p>", page.index('data-testid="run-attention"'))]
        self.assertNotIn("/runs/2026", notice)  # 기록을 다시 나열하지 않는다
        # 검토 필요 = 예전 기준(도달하지 못함·판정 불가인데 사람 검수 없음, 가짜 AI 제외): fail, unc, blk(저장 판정 FAILURE).
        # 실행 오류는 다시 수행할 대상이고, 클릭 없이 끝난 예전 기록(old)은 예전 기준에서도 검토 대상이 아니다
        self.assertIn("검토가 필요한 기록 3건", notice)
        self.assertIn("review=needed", notice)
        self.assertEqual(sorted(names(self.c.get("/runs?review=needed").get_data(as_text=True))),
                         sorted(["환불 규정을 찾는다", "신청 서류를 찾는다", "배송비를 확인한다"]))
        filtered = self.c.get("/runs?q=환불").get_data(as_text=True)
        self.assertIn("(전체 기준 · 지금 결과 중 1건)", filtered)
        for pid in ("20261102T000000Z_fail", "20261103T000000Z_unc", "20261104T000000Z_blk"):
            reviews.add_review(self.root, pid, "agree", "확인함", "검수자")
        page = self.c.get("/runs").get_data(as_text=True)
        self.assertNotIn('data-testid="run-attention"', page)  # 검토할 것이 없으면 안내를 숨김
        self.assertIn('data-testid="run-empty-review"', self.c.get("/runs?review=needed").get_data(as_text=True))
        self.assertEqual(len(names(self.c.get("/runs?review=done").get_data(as_text=True))), 3)

    def test_filters_combine_sort_and_back_link(self):
        self.assertEqual(names(self.c.get("/runs?q=shop.example").get_data(as_text=True)), ["배송비를 확인한다"])  # 도메인 검색
        self.assertEqual(names(self.c.get("/runs?q=찾는다&verdict=reached").get_data(as_text=True)), ["요금표를 찾는다"])
        self.assertEqual(names(self.c.get("/runs?q=찾는다&exec=completed&sort=old").get_data(as_text=True)),
                         ["요금표를 찾는다", "환불 규정을 찾는다", "신청 서류를 찾는다"])
        self.assertEqual(names(self.c.get("/runs?verdict=reached&review=none&exec=completed").get_data(as_text=True)), ["요금표를 찾는다"])
        empty = self.c.get("/runs?q=없는과제&verdict=reached").get_data(as_text=True)
        self.assertIn('data-testid="run-empty-filtered"', empty)
        self.assertIn('data-testid="run-reset"', empty)
        page = self.c.get("/runs?q=찾는다&sort=old").get_data(as_text=True)
        href = re.search(r'class="rl-row run-row" href="([^"]+)"', page).group(1).replace("&amp;", "&")
        u = urlparse(href)
        self.assertEqual(u.path, "/runs/20261101T000000Z_ok")
        back = unquote(parse_qs(u.query)["back"][0])
        self.assertEqual(parse_qs(urlparse(back).query), {"q": ["찾는다"], "sort": ["old"]})
        detail = self.c.get(href.split("#")[0]).get_data(as_text=True)
        self.assertIn('data-testid="crumb-back-runs"', detail)
        self.assertIn(back.replace("&", "&amp;"), detail)
        self.assertNotIn('href="https://evil', self.c.get("/runs/20261101T000000Z_ok?back=https://evil.example/").get_data(as_text=True))

    def test_running_task_and_empty_and_error_states(self):
        store, _ = diagnosis.runtime(self.root)  # 처음 만들 때 '수행 중'을 중단으로 정리하므로 먼저 만든다
        d = store.create("https://run.example/", None)
        store.update(d["diagnosis_id"], lambda x: x.update(status="running", tasks=[
            {"task_id": "T-001", "goal": "지금 수행 중인 과제", "status": "running", "enabled": True}]))
        page = self.c.get("/runs").get_data(as_text=True)
        self.assertIn("지금 수행 중인 과제", page)
        self.assertIn('rl-badge k-running">실행 중', page)
        self.assertEqual(names(self.c.get("/runs?exec=running").get_data(as_text=True)), ["지금 수행 중인 과제"])
        with patch.object(result_view, "list_runs", side_effect=OSError("disk")):
            r = self.c.get("/runs")
        self.assertEqual(r.status_code, 503)
        self.assertIn('data-testid="run-error"', r.get_data(as_text=True))
        shutil.rmtree(self.root / "data")
        self.assertIn('data-testid="run-empty"', self.c.get("/runs").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
