"""사이트 탐색 초기 사이트(운영팀 등록, src/knowledge/explore_sites_v1.json)를 넣는다.

여러 번 돌려도 같다: 이미 있는 사이트는 건드리지 않는다(운영 중 고친 내용을 덮어쓰지 않음). 저장소는 계정과 같은 곳 —
DATABASE_URL이 있으면 그 Postgres, 없으면 data/detour.db. 사이트 탐색 화면도 처음 열릴 때 같은 함수를 부른다.

    python tools/seed_explore_sites.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import community_hub  # noqa: E402

if __name__ == "__main__":
    print(f"새로 넣은 사이트 {community_hub.seed_sites(ROOT)}개")
