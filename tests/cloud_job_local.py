"""테스트 전용: 가짜 Sandbox(test_cloud)가 별도 프로세스로 작업을 돌릴 때 쓴다.
로컬 fixture 사이트(127.0.0.1)를 열 수 있게 정책만 바꾸고 src.cloud_job을 그대로 실행한다. 인자: app_dir kind diagnosis_id
"""

import sys

app_dir, kind, diagnosis_id = sys.argv[1:4]
sys.path.insert(0, app_dir)

from src import browser_safety, cloud_job  # noqa: E402

browser_safety.default_policy = lambda: browser_safety.NetworkPolicy.for_local_testing()
sys.exit(cloud_job.main(kind, diagnosis_id))
