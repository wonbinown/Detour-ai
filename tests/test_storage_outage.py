"""운영 장애 회귀(2026-11-16): Vercel Blob 저장소가 사용 한도 초과로 정지(Store is suspended, 읽기 HTTP 403)되자
새 진단 요청(POST /diagnoses)이 HTTP 500으로 끝났다. 정지 중에는 500 대신 503과 안내를 보이고, 멈춘 진단을 남기지 않는다.
Blob은 로컬 폴더(DETOUR_BLOB_DIR)로 두고, 운영처럼 목록 조회는 되지만 읽기·쓰기는 실패하게 만든다. Sandbox는 띄우지 않는다.
"""
from unittest.mock import patch

import pytest
from vercel.blob.errors import BlobAccessError, BlobStoreSuspendedError

from src import cloud_store, diagnosis
from tests.test_job_queue import QueueTestBase

pytestmark = pytest.mark.unit


class SuspendedBlob:
    """정지된 저장소: 목록은 보이고(운영 로그와 같다), 읽기는 403, 쓰기는 정지 오류."""

    def __init__(self, real):
        self.real = real

    def query_blobs(self, *a, **kw):
        return self.real.query_blobs(*a, **kw)

    def get_blob(self, *a, **kw):
        raise BlobAccessError("Blob request failed with HTTP 403")

    def put_blob(self, *a, **kw):
        raise BlobStoreSuspendedError()

    def delete_blob(self, *a, **kw):
        raise BlobStoreSuspendedError()


class StorageOutageTest(QueueTestBase):
    def suspend(self):
        real = cloud_store._blob()
        p = patch.object(cloud_store, "_blob", lambda: SuspendedBlob(real))
        p.start()
        self.addCleanup(p.stop)

    def test_new_diagnosis_gets_503_notice_not_500(self):
        c = self.visitor()
        c.get("/")  # 정상일 때 한 번 받아 둔 인스턴스(정지 전 묶음은 이미 적용됨)
        self.suspend()
        r = c.post("/diagnoses", data={"url": "https://example.com"})
        self.assertEqual(r.status_code, 503)
        body = r.data.decode("utf-8")
        self.assertIn("저장소를 일시적으로 사용할 수 없어", body)
        self.assertNotIn("Blob", body)  # 내부 원인·서비스 이름은 보이지 않는다
        self.assertFalse([d for d in self.store().list() if d["status"] in diagnosis.ACTIVE])  # 멈춘 진단을 남기지 않는다
        self.assertEqual(self.launched, [])

    def test_pages_render_with_notice_and_notice_clears_after_recovery(self):
        c = self.visitor()
        self.suspend()
        c.post("/diagnoses", data={"url": "https://example.com"})
        r = c.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('data-testid="storage-outage"', r.data.decode("utf-8"))
        cloud_store._state["outage_at"] = 0.0  # 복구(다음 성공한 읽기·쓰기에서 지워진다)
        self.assertNotIn('data-testid="storage-outage"', c.get("/").data.decode("utf-8"))

    def test_other_errors_are_not_disguised_as_outage(self):
        self.assertFalse(cloud_store.is_outage_error(ValueError("x")))
        try:
            try:
                raise BlobStoreSuspendedError()
            except Exception as inner:
                raise RuntimeError("outer") from inner
        except RuntimeError as e:
            self.assertTrue(cloud_store.is_outage_error(e))
