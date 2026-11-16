# DETOUR AI 코드 리뷰 — D-058/D-059(600bcae) + 관련 운영 경로(65c87cc) (gstack /review 기준)

PR type: application · 리뷰 일시 2026-11-16 · gstack v1.99.5.0 `review/checklist.md` + specialists 적용

## 오케스트레이터 재검증과 조치 (2026-11-16 21:00 KST 기준)
리뷰는 독립 리뷰 에이전트가 썼고, 아래 항목은 오케스트레이터가 운영 코드에서 다시 확인했다.

| ID | 재검증 | 조치 |
|---|---|---|
| H-3 | 65c87cc `src/access.py` `WRITE_ENDPOINTS`에 `cancel_diagnosis`·`publish_diagnosis`·`withdraw_diagnosis`·`challenge_new`·`issue_status_new`가 없음을 확인. 확장한 `tests/test_auth.py::test_viewer_cannot_write`가 수정 전 코드에서 `303 != 403 : /d/<id>/cancel`로 실패 | **이번 작업에서 수정**(`access.py` 5개 추가, D-059 병합 시 `fc_new` 추가) |
| C-1 | 65c87cc `src/cloud_store.py:325-344` `push`가 요청 시작 스냅숏 대비 변경만 올리고, `put_blob` 실패 시 변경 목록을 남기지 않음을 확인 | Blob 호출 절감을 진행 중인 세션(detourai-28·92)에 전달 — `cloud_store`·`web_app`를 그 세션들이 고치는 중이라 같은 파일 동시 수정을 피함 |
| H-1 | `git merge-tree` 충돌은 리뷰 에이전트 결과를 인용(재실행하지 않음) | D-058/D-059를 배포할 세션(detourai-28)에 전달 |
| M-5 | `push` 성공마다 `compact()`→`_listing()` 호출을 위 코드에서 확인 | Blob 절감 세션에 전달 |
| L-7 | 65c87cc 사본에서 `tests/test_deploy.py::PolicyPagesTest::test_footer_and_policy_pages` 실패 재현(제 변경과 무관한 기존 실패) | 기록만(처리방침 문구 판단 필요) |
| H-2·M-1·M-2·L-1 | 이미지 분석은 운영 기본값 꺼짐(`DETOUR_FEATURES` 미설정, `vercel env ls production`에 없음) | 기능을 켜기 전 필수 수정으로 전달 |

### 조치 결과 (2026-11-16 22:40 KST, 운영 `prjprd-import` = aaf28c4)
| ID | 상태 | 커밋 |
|---|---|---|
| C-1 | **운영 반영** — 저장소를 Neon으로 전환(D-061, `DETOUR_STORAGE=neon`), 저장 실패 경로를 기억해 재시도, 기록을 바꾸는 POST는 저장 실패 시 503 | 20377df (detourai-92) |
| H-1 | **해결** — D-058·D-059를 65c87cc 위로 rebase, `create_diagnosis`에 장애 확인 유지 | 13eece2·9c51aa7 (detourai-28) |
| H-2·M-1 | 수정 커밋 있음, **운영 미반영**(운영은 이미지 분석 꺼짐) | 6687501 (detourai-28, `ui-ac-design`) |
| H-3 | **운영 반영** — viewer 차단 5개 경로 + D-059 `fc_new` | 4d78502 (이 감사) · aaf28c4 (detourai-92) |
| M-5 | **운영 반영** — 대기열 Neon `queue_kv`, push마다 하던 compact 제거 | 26ff42c (detourai-28) |
| L-7 | **해결** — 처리방침 문구 테스트 기대값 수정. aaf28c4 + 글꼴 정정에서 전체 562 통과·실패 0 | 26ff42c |
| 나머지 MEDIUM·LOW·INFO | 미조치 — 최종 보고의 '다음 개선 방향'에 반영 | — |

재현 스크립트는 임시 폴더에서 `evidence/review_repro.py`로 옮겨 보존했다(가짜 키 `sk-test-not-real`, 네트워크 없음). 아래 본문의 `scratchpad/...` 경로는 리뷰 당시의 임시 위치다.

---

- 리뷰 대상: `git -C C:/DetourAI/prjprd-d059 diff origin/prjprd-import...600bcae` (merge-base d5f98d3, 36개 파일, +2754/−36)
- 함께 본 운영 코드: `C:/DetourAI/prjprd-gstack` = `origin/prjprd-import` 65c87cc(D-057 + Blob 장애 503 핫픽스)
- 기준: gstack `review/checklist.md` 전 항목(Pass 1·2·Sideways sweep) + specialists(security·red-team·data-migration·testing·performance)
- 방식: 읽기 전용. 저장소 파일 수정·커밋·푸시·유료 API·운영 사이트 요청·Vercel/Blob CLI 없음. 재현은 스크래치 복사본(`git archive`)과 임시 폴더에서만 했다(아래 "검증 방법").
- 등급: CRITICAL(운영 장애·데이터 유실·심각한 보안) / HIGH(핵심 기능 실패) / MEDIUM(UX·기능 오류) / LOW(경미) / INFO(장기 제안)
- 확신도: **확인됨** = 끝까지 코드 추적 또는 테스트로 재현 / **추정** = 그럴듯하지만 증명 못 함

## 요약

| 등급 | 수 | ID |
|---|---|---|
| CRITICAL | 1 | C-1 |
| HIGH | 3 | H-1, H-2, H-3 |
| MEDIUM | 6 | M-1 ~ M-6 |
| LOW | 10 | L-1 ~ L-10 |
| INFO | 5 | I-1 ~ I-5 |

배포 전에 꼭 정리할 것(우선순위 순):
1. **H-1** 600bcae는 운영 핫픽스 65c87cc를 포함하지 않고, `create_diagnosis`에서 실제로 충돌한다. 충돌을 잘못 풀면 Blob 장애 때의 503 보호가 사라진다.
2. **C-1** Blob이 정지된 지금, 공개 취소·공유 해제·검토 저장은 화면에서 성공처럼 보여도 다른 인스턴스에 전파되지 않는다. 다른 인스턴스는 공개 취소한 진단을 계속 공개 상태로 보여 줄 수 있다(운영 코드, D-058/059가 만든 문제는 아님).
3. **H-2** 이미지 분석을 켜는 순간, 쿠키를 보내지 않거나 동시에 요청하면 하루 10회 한도를 우회해 OpenAI 호출 수에 전체 상한이 없다(재현함). 지금은 Vercel에서 기능이 꺼져 있다.
4. **H-3** 작업 공간의 viewer(보기 전용)가 진단을 커뮤니티에 공개할 수 있다(재현함). D-059의 `fc_new`도 같은 구멍이다.
5. **M-5** 공유용 대시보드(`/d/<id>/dashboard`)가 Blob 동기화 대상이라, 공유될수록 Blob 목록 조회(고급 작업)가 늘어난다. 진행 중인 "Blob 호출 줄이기" 작업 범위에 넣어야 한다.

---

## CRITICAL

### C-1. Blob 장애나 push 실패 때 파일 기반 쓰기(공개 취소·공유 해제·검토 등)가 다른 인스턴스로 가지 않음. 권한 판단은 그 파일을 기준으로 함
- **등급**: CRITICAL (데이터 유실 + 공개 취소라는 개인정보 보호 장치 실패). 조건: Blob 장애 중(지금 운영 상태)이거나 push가 한 번 실패한 경우.
- **위치**: 둘 다(65c87cc·600bcae). D-058/059가 만든 문제는 아니다.
  - `src/cloud_store.py:293-311` (`push`: 이번 요청에서 바뀐 파일만 올리고, 실패해도 다시 시도하지 않음)
  - `src/web_app.py`(600bcae) `_cloud_sync_out` 176-184: 예외를 로그로만 남김. 65c87cc는 171행에서 `note_error`만 추가됨
  - `src/web_app.py:929-937`(600bcae) / `911-`(65c87cc) `withdraw_diagnosis`, `1574-1577` / `1548-` `unshare_diagnosis`, `1596-` / `1570-` `review_diagnosis_task`
  - `src/access.py:234-235`(600bcae) / `232`(65c87cc) `can_view_diag`: 공개 여부를 Neon 색인이 아니라 `diagnosis.json`의 `visibility`로 판단
  - 65c87cc의 장애 차단(`cloud_store.outage()`)은 `web_app.py:693, 769, 800`(새 진단·수행 시작·이어서 수행)에만 있음
- **재현 조건**: Blob이 정지된 상태(BlobStoreSuspendedError·403)에서, 공개 진단의 소유자가 인스턴스 A에서 "공개 취소"를 누른다. 요청 전에 파일을 받아 둔 따뜻한(warm) 인스턴스 B로 다른 사람이 `/d/<id>`, 과제 상세, 스크린샷 주소를 연다. 공유 링크 해제(`/unshare`)도 같다.
- **근거**:
  ```python
  # cloud_store.push — before(요청 시작 때 스냅숏) 이후 바뀐 것만 올린다. 실패한 변경을 기억했다가 다시 올리지 않는다
  changed = [rel for rel, sig in after.items() if before.get(rel) != sig and synced.get(rel) != sig]
  ...
  _blob().put_blob(f"{_dp()}{name}.tar.gz", tar_files(root, changed), ...)
  # web_app.withdraw_diagnosis — Neon은 바로 비공개로 바뀌지만, 파일은 이 인스턴스에만 남는다
  community_hub.withdraw(PROJECT_ROOT, diagnosis_id)
  store.update(diagnosis_id, lambda d: (d.pop("visibility", None), d.pop("published_at", None)))
  flash("공개를 취소했습니다. 이제 나만 볼 수 있습니다...")
  # access.can_view_diag — 파일의 visibility를 본다
  return owns_diag(diag) or is_community(diag) or (share_token(diag) ... in shared_tokens())
  ```
  push가 실패하면 그 요청의 변경은 다시 올라가지 않는다. 같은 인스턴스가 나중에 `compact()`로 전체 압축본을 만들 때 우연히 함께 올라갈 수는 있다. 그래서 장애가 풀린 뒤에도 Blob에는 `visibility=community`인 예전 파일이 남는다. 새로 뜨는 인스턴스는 이 파일을 받아 진단을 링크로 다시 공개하고, Neon 색인(탐색 목록)은 비공개로 둔다. 공유 토큰도 `diagnosis.json`에만 있어서 해제가 같은 식으로 사라진다. 검토 저장(`save_review`) 등 파일에만 쓰는 기록도 사용자에게는 저장됐다고 보이지만 유실될 수 있다. 장애 중 안내 문구는 "이미 저장된 기록은 지워지지 않았다"고만 하고, 지금 하는 쓰기가 남지 않는다는 점은 알리지 않는다.
  - 대조: 60초 챌린지(`challenge.ensure_source_public`)와 D-059 대시보드(`ux_dashboard`)는 **Neon `is_public`**을 함께 보므로 공개 취소가 바로 반영된다. 이 둘은 문제없다.
- **수정 방법**:
  1. 공개·비공개 판단을 Neon 하나로 모은다: `can_view_diag`에서 `is_community(diag)` 대신(또는 함께) `community_hub.is_public()`을 본다(요청당 1회 캐시). 공유 토큰도 Neon 테이블로 옮긴다.
  2. `cloud_store.outage()`일 때는 publish·withdraw·share·unshare·review 같은 파일 쓰기를 503으로 막는다(핫픽스가 새 진단을 막은 것과 같은 방식).
  3. push가 실패한 파일 목록을 `_state`에 남겨 두었다가 다음 성공한 push에 함께 올린다.
- **확신도**: 확인됨(코드 경로를 끝까지 추적). 여러 인스턴스 상황 자체는 로컬에서 재현하지 않았다.

---

## HIGH

### H-1. 600bcae에 운영 핫픽스(65c87cc)가 없고, `create_diagnosis`에서 병합 충돌이 남
- **위치**: 600bcae `src/web_app.py:705-727`, 65c87cc `src/web_app.py:678-705`
- **재현 조건**: `git merge-tree --write-tree origin/prjprd-import 600bcae` 결과는 `CONFLICT (content): Merge conflict in src/web_app.py` 하나다(트리 70929da). merge-base는 d5f98d3이고, 600bcae는 핫픽스 이전 코드에서 갈라졌다.
- **근거**(충돌 구간 요약):
  ```
  <<<<<<< origin/prjprd-import
      busy = ...start_blocked_reason(workspace=access.workspace_for_new())
      if cloud_store.outage():  return page(STORAGE_DOWN_MESSAGE, url, 503)
      diag = store.create(...)
      try: worker.submit("prepare", ...)
      except Exception as e: if not cloud_store.note_error(e): raise ... status="failed", error_kind="service" ... 503
  =======
      with _CREATE_LOCK:
          busy = ...start_blocked_reason(workspace=..., owner=_quota_owner(), member=bool(g.get("user")))
          ...
          diag = store.create(...); store.update(... quota_owner ...)
      worker.submit("prepare", diag["diagnosis_id"])
  >>>>>>> 600bcae
  ```
  충돌을 600bcae 쪽으로 풀면 장애 중에도 진단이 만들어진다. 그 진단은 `submit`의 하루 한도표 쓰기(Blob)에서 실패하고 `preparing`으로 남는다(`cloud_job`이 없으니 `_refresh`가 정리하지 않음). 그러면 그 방문자는 "이미 진행 중인 진단이 있습니다"에 계속 막힌다. 다른 Blob 예외는 핫픽스의 전역 처리기 덕분에 503으로 바뀌지만, 이렇게 멈춘 기록은 남는다.
- **수정 방법**: 두 변경을 함께 둔다. `with _CREATE_LOCK:` 안에서 `busy` 확인 → `cloud_store.outage()` 확인 → `store.create` + `quota_owner` 기록 순서로 하고, lock 밖의 `submit`은 핫픽스의 try/except로 감싼다. 장애로 실패 처리할 때는 `error_kind="service"`를 남겨 D-058 `no_result`가 횟수를 돌려주게 한다. 병합한 뒤 `tests/test_storage_outage.py`(65c87cc)와 `tests/test_quota_policy.py`(600bcae)를 함께 돌린다. 지금은 두 파일이 서로 다른 브랜치에만 있다.
- **확신도**: 확인됨(merge-tree로 충돌 확인. 잘못 풀었을 때의 동작은 코드로 추적함).

### H-2. 이미지 분석의 하루 10회 한도를 쿠키 없이 또는 동시 요청으로 우회할 수 있고, 전체 상한이 없어 OpenAI 호출 비용에 끝이 없음
- **위치**: 600bcae에만 있음. `src/image_ux.py:216-240`(`analyze`: 확인 → 호출 → 저장), `src/image_ux.py:189-192`(`used_today`), `src/web_app.py:2745-2746`(`_image_owner`), `src/web_app.py:284-286`(`_quota_owner`), `src/access.py:144-148`(쿠키가 없으면 요청마다 새 익명 공간)
- **재현 조건**: `DETOUR_FEATURES`에 `image_analysis`가 있는 배포(Vercel 기본값은 꺼짐. 로컬·비Vercel은 켜짐, L-9 참고). `Origin` 헤더만 맞추고 쿠키를 저장하지 않는 스크립트로 POST `/analyze/image`를 반복하거나, 같은 쿠키로 동시에 보낸다.
- **근거**:
  ```python
  if used_today(root, owner) >= DAILY_LIMIT:   # 확인
      raise ImageError(...)
  ...
  raw = llm_client.call_llm_multimodal_json(...)   # 수 초~수십 초
  ...
  conn.execute("INSERT INTO image_analyses VALUES ...")   # 저장(이때부터 셈)
  ```
  재현(스크래치, fake LLM, SQLite):
  - 쿠키 없는 요청 15회 → **15회 모두 200** (`COOKIELESS_OK 15 of 15`). 요청마다 `secrets.token_urlsafe(32)`로 새 owner가 생긴다.
  - 같은 쿠키로 16개를 동시에 보냄(LLM 0.4초 지연) → **16회 모두 200** (`RACE_CODES [200 ×16]`, 한도 10).
  - 같은 쿠키로 차례로 보내면 11번째가 429다(정상 동작).

  진단(D-058)에는 전체 하루·월 예산(10/100, Blob 원자 표)이 있지만, 이미지 분석에는 **전체 상한이 없다**. 남은 장치는 프로세스별 `DETOUR_MAX_LLM_CALLS`(300회, 재시작 전까지 누적)와 시간당 600회뿐이다. Vercel이 인스턴스를 늘리면 이 상한도 그만큼 늘어난다. gstack 기준의 "uncapped spend"에 해당하므로 **기능을 켜는 순간 CRITICAL**로 봐야 한다.
- **수정 방법**: (1) Neon에 전체 하루 상한(예: `image_analyses` 오늘 행 수 ≥ N이면 거절)을 둔다. (2) 확인과 예약을 원자적으로 한다: 먼저 `pending` 행을 넣고(owner·날짜별 카운터를 `INSERT ... ON CONFLICT DO UPDATE ... RETURNING`), 실패하면 지운다. (3) 쿠키 없는 익명 요청(`g.new_guest_token`이 이번 요청에서 막 생긴 경우)은 분석을 거절하고 쿠키를 받은 뒤 다시 시도하게 한다. 같은 방식은 진단 한도(M-3)에도 쓸 수 있다. (4) 필요하면 IP 기반의 아주 느슨한 상한을 둔다(처리방침에 반영 필요).
- **확신도**: 확인됨(테스트로 재현).

### H-3. 작업 공간 viewer(보기 전용)가 진단을 커뮤니티에 공개·취소하고, 챌린지·첫 클릭 테스트를 만들 수 있음
- **위치**: 둘 다. `src/access.py:36-39`(600bcae) / `34-37`(65c87cc) `WRITE_ENDPOINTS`에 `publish_diagnosis`·`withdraw_diagnosis`·`challenge_new`가 없고, 600bcae는 `fc_new`도 없다. `src/web_app.py:908`(`publish_diagnosis`)와 `_load_diag_or_404`는 `owns_diag`(공간이 같은지)만 본다. `community_hub.publish`(`src/community_hub.py:173-190`)는 역할을 확인하지 않는다.
- **재현 조건**: 소유자가 viewer를 초대 → viewer가 그 공간으로 전환 → POST `/d/<id>/publish`(`pii_confirmed=yes`).
- **근거**:
  ```python
  WRITE_ENDPOINTS = {"create_diagnosis", "start_diagnosis", ..., "share_diagnosis", "unshare_diagnosis"}  # publish/withdraw/challenge_new/fc_new 없음
  if request.method == "POST" and endpoint in access.WRITE_ENDPOINTS and not access.can_write():
      abort(403)
  ```
  재현(스크래치, `DETOUR_AUTH=on`, SQLite): viewer의 `/d/<id>/start`는 403(정상)이지만, `/d/<id>/publish`는 **303이고 `community_hub.is_public()==True`**다(`VIEWER_PUBLISH_STATUS 303 PUBLIC True`). 기존 `tests/test_auth.py::test_viewer_cannot_write`는 create/start/resume/task-set만 확인한다.
- **수정 방법**: `WRITE_ENDPOINTS`에 `publish_diagnosis`, `withdraw_diagnosis`, `challenge_new`, `fc_new`를 넣는다. 더 근본적으로는 `_load_diag_or_404(write=True)` 안에서 `access.can_write()`를 함께 확인해, 목록에 빠뜨려도 막히게 한다. `test_viewer_cannot_write`에 이 경로들을 추가한다.
- **확신도**: 확인됨(테스트로 재현).

---

## MEDIUM

### M-1. 이미지 분석 결과 응답이 Vercel 함수 응답 한도(4.5MB)를 넘을 수 있음. OpenAI 호출과 저장은 이미 끝난 뒤
- **위치**: 600bcae `src/web_app.py:2771-2775`, `templates/image_result.html`의 `<img src="{{ preview }}">`
- **재현 조건**: 약 3.3MB를 넘는 PNG·JPEG·WebP(최대 4MB 허용)
- **근거**: `preview = f"data:{out['mime']};base64," + base64.b64encode(out["clean_bytes"])`. base64는 크기를 4/3배로 늘린다. 재현: 업로드 4,093,608B → **HTML 응답 5,468,237B**(로컬 test client, 200). Vercel Functions는 요청·응답 본문을 4.5MB로 제한한다. 그래서 운영에서는 큰 이미지가 OpenAI 호출과 결과 저장을 마친 뒤 플랫폼 오류로 끝나 사용자에게 결과가 보이지 않는다. 결과는 "내 분석 목록"에는 남는다.
- **수정 방법**: 미리보기는 서버가 다시 보내지 말고, 브라우저가 이미 가진 파일(`URL.createObjectURL`)로 그린다. 결과 페이지에는 영역 좌표만 보낸다. 또는 미리보기를 보낼 수 있는 업로드 상한을 3MB로 낮춘다.
- **확신도**: 응답 크기는 확인됨(재현). Vercel에서의 실제 실패는 추정(문서화된 한도 기준, 배포에서 재현 안 함).

### M-2. 이미지 분석의 OpenAI 호출이 웹 함수 안에서 동기로 돌아 기존 안전장치와 맞지 않음(시간 상한·프로세스 누적 상한)
- **위치**: 600bcae `src/image_ux.py:231`, `src/llm_client.py:135-139, 201-222, 281-288`, `vercel.json` `maxDuration: 300`
- **재현 조건**: (a) OpenAI가 느릴 때. (b) 같은 인스턴스에서 이미지 분석이 누적 300회를 넘을 때.
- **근거**:
  - `hard_deadline_seconds = timeout * (MAX_RETRIES+1) + 15 = 120*3+15 = 375초`로, 함수 최대 300초보다 길다. Vercel이 먼저 함수를 끊으면 OpenAI 비용은 나가고 결과는 저장되지 않으며 횟수도 차감되지 않는다. 사용자는 다시 시도한다.
  - 진단은 `call_budget()`로 범위를 잡지만 이미지 분석은 범위 밖이라 프로세스 누적 `_call_count`(기본 300, 줄어들지 않음)를 쓴다. 재현(가짜 OpenAI 클라이언트, 네트워크 없음, `DETOUR_MAX_LLM_CALLS=3`): 응답 코드 **[200, 200, 200, 502, 502]**. 오래 켜진 인스턴스에서는 300회 뒤 그 인스턴스의 모든 이미지 분석이 "AI 분석 서비스에 연결하지 못했습니다"로 실패한다. 같은 재현에서 `store=False`가 실제로 전달되는 것도 확인했다.
- **수정 방법**: 이미지 분석은 `OpenAI(timeout=60, max_retries=1)` 같은 별도의 짧은 상한과 `DETOUR_LLM_HARD_DEADLINE`보다 짧은 전용 deadline(예: 90초)으로 부른다. 프로세스 누적 상한 대신 `call_budget(1)` 범위 안에서 부르고, 전체 비용 상한은 H-2의 Neon 일일 상한으로 지킨다.
- **확신도**: 프로세스 상한은 확인됨(재현). 300초 절단은 추정(값 비교로만 확인).

### M-3. 진단 이용 횟수(D-058)를 쿠키 미전송이나 여러 인스턴스 동시 요청으로 우회해 전체 하루 10건을 혼자 다 쓸 수 있음
- **위치**: 둘 다. 600bcae `src/web_app.py:702-726`(`_CREATE_LOCK`은 프로세스 안에서만), `src/cloud_runner.py:442-472`, `src/access.py:144-148`
- **재현 조건**: (a) 쿠키를 저장하지 않는 클라이언트가 POST `/diagnoses`를 반복한다. 요청마다 새 익명 공간이 생겨 "진행 중 1건"·"하루 3회"·"연속 간격" 검사가 모두 새로 시작된다. (b) 같은 쿠키로 동시에 보낸 요청이 서로 다른 Vercel 인스턴스로 가면, 둘 다 `pull(force=True)` 시점에 상대 진단을 보지 못한다(상대 기록은 응답 뒤 push로 올라감).
- **근거**: `_CREATE_LOCK = threading.Lock()  # 같은 인스턴스에서 ...`. 테스트 `test_same_user_double_submit_creates_one`도 한 프로세스 안 스레드 4개만 확인한다. 전체 예산표(`_take_budget_tickets`)는 원자적이라 **총량 10건/일은 지켜진다**. 하지만 한 사람이 그 10건을 모두 써서 다른 사용자가 하루 동안 못 쓰게 만들 수 있다(가용성). (a)의 메커니즘은 H-2에서 이미지 분석으로 재현한 것과 같은 `load_context`다.
- **수정 방법**: H-2와 같다. 쿠키를 처음 받는 요청에서는 진단을 만들지 않고 쿠키를 받은 뒤 다시 시도하게 한다(또는 짧은 확인 단계). 사용자별 "진행 중 1건"은 Blob의 원자 쓰기(`queue/<env>/owner/<owner>.json` create_exclusive)나 Neon 행 잠금으로 인스턴스 사이에서도 지킨다. 다만 Blob 고급 작업이 늘어나므로 Neon 쪽을 권장한다.
- **확신도**: (a)는 확인됨(코드 추적, 같은 메커니즘을 H-2에서 재현). (b)는 추정(여러 인스턴스 재현 불가).

### M-4. "로그인하면 하루 30회" 안내가 전체 하루 10건 예산과 맞지 않고, 남은 횟수 표시가 전체 마감을 반영하지 않음
- **위치**: 600bcae `src/cloud_runner.py:94-114`(`_daily_limit` 기본 `monthly//10 = 10`, `_member_daily_limit` 30), `src/cloud_runner.py:429-440`(`quota_today`), `templates/_new_diagnosis.html`(`login-benefit`)
- **재현 조건**: 운영 기본 환경값(`DETOUR_DAILY_LIMIT`·`DETOUR_MONTHLY_LIMIT` 미설정). D-058 문서에도 "전체 예산(하루 10, 월 100)"으로 적혀 있다.
- **근거**: 회원 30회는 전체 10건/일 안에서는 닿을 수 없는 숫자인데 "로그인하면 하루 최대 30회 진단할 수 있습니다"라고 약속한다. 홈의 "오늘 남은 AI 진단 30/30회"는 본인 기록만 세므로, 전체 10건이 이미 찼을 때도 30으로 보이다가 누르면 429("오늘 전체 진단 수(10건)가 찼습니다")를 받는다. 월 100건 기준이면 회원 한 명이 30회씩 쓸 때 3~4일이면 한 달 예산이 끝난다.
- **수정 방법**: `quota_today`가 `min(개인 남은 수, 전체 남은 수)`를 보여 주고, 전체가 찼으면 그 사실을 안내한다. 로그인 혜택 문구는 "최대 30회(서비스 전체 하루 한도 안에서)"처럼 고치거나, 회원 한도를 전체 예산에 맞춘다. 제품 결정 사항이라 D-058에 적어 둔다.
- **확신도**: 확인됨(기본값과 템플릿 추적).

### M-5. D-058/D-059가 Blob 고급 작업(목록·쓰기)을 늘리는 지점. 지금 정지 원인과 같은 자원
- **위치**:
  - 600bcae `src/web_app.py:138-141` `_NO_SYNC`에 `ux_dashboard`와 `fc_new`가 없음 → `src/web_app.py:145-160` `_cloud_sync_in`이 요청마다 `cloud_store.pull()`을 부름(인스턴스당 `DETOUR_SYNC_TTL`=60초에 한 번 `query_blobs` 목록 조회). POST `fc_new`는 `force=True`라 요청마다 목록을 조회함.
  - 600bcae `src/cloud_runner.py:87-91` `_max_active` 기본 1→3, `src/cloud_runner.py:584-599` `_take_slot`이 항상 slot-0부터 `create_exclusive`(put)를 시도함 → 자리가 n개 차 있으면 할당마다 put이 n번 더 듦(최대 +2. 실패한 조건부 put도 셈에 들어가는지는 확인 못 함).
  - (기존, 둘 다) `src/cloud_store.py:307-310` push가 성공할 때마다 `compact()` → `_listing()`(목록 조회 1회). 쓰기 요청 하나에 고급 작업이 최소 2회 든다.
- **재현 조건**: 공개 대시보드 링크를 공유해 여러 사람이 열 때. 대기열에 진단이 몰릴 때.
- **근거**: 대시보드는 D-059가 "공유형"으로 만든 공개 페이지라 익명 트래픽이 생긴다. 이 페이지에 필요한 데이터 중 파일은 진단 기록·관찰 기록뿐이고, 참여 집계는 Neon에 있다. 인스턴스 하나가 1분에 한 번씩 non-_NO_SYNC 요청을 받으면 목록 조회가 하루 1,440회가 되는데, 코드 주석상 Hobby 고급 작업 한도는 월 2,000회다.
- **수정 방법**: `ux_dashboard`를 `_NO_SYNC`에 넣고, 파일이 없을 때만 `pull()`한다(`challenge_image`·`fc_image`와 같은 방식). `fc_new`도 GET은 `_NO_SYNC`로 처리한다. `_take_slot`은 `list` 없이 `read_entry`(get = 단순 작업)로 빈 자리를 먼저 확인한 뒤 put한다. `compact()`는 push마다 하지 말고 확률적으로(예: 1/20) 또는 Cron에서만 한다. 진행 중인 "Blob 호출 줄이기" 변경 범위에 이 세 곳을 명시한다.
- **확신도**: 호출 경로는 확인됨(코드). 월 사용량에 미치는 크기는 추정.

### M-6. 테스트 공백: 깨끗한 체크아웃에서 D-059 E2E가 전부 skip되고, 운영 실패 모드는 검증하지 않음
- **위치**: 600bcae `tests/test_ux_features_e2e.py:25`(모듈 전체 `skipif`: `data/runs/<OBS>` 필요), `tests/test_user_scenarios_e2e.py:228`, `tests/test_challenge.py:26,155`(`data/path_runs/<RUN>` 필요). `.gitignore:9,11`(`data/runs/`, `data/path_runs/`). `tests/conftest.py:17` `BROWSER_MODULES`에 새 E2E 모듈이 없음
- **재현 조건**: `C:/DetourAI/prjprd-d059`(실제 기록 없음)에서 `pytest -m unit` → **364 passed, 25 skipped, 1 failed**. skip된 것 중에는 D-059 E2E 5개 전부, 챌린지 4개, 사용자 시나리오 챌린지 1개, community·explore 15개가 있다.
- **근거**: D-059 기능의 E2E 검증은 개발자 PC의 gitignore된 실제 기록에만 기대고 있어 CI나 새 체크아웃에서는 조용히 skip된다. 또 Chromium을 띄우는 `test_user_scenarios_e2e`·`test_ux_features_e2e`(7개)가 conftest 분류에서 빠져 `unit`으로 표시되므로, `-m unit`이 Chromium·pgserver를 띄우고 `-m browser`는 이 7개를 빠뜨린다. 검증하지 않는 운영 실패 모드는 아래 "테스트" 절에 정리했다.
- **수정 방법**: 필요한 실제 기록(AWS 관찰 228KB·실행 1.2MB)을 개인정보를 확인한 뒤 `tests/fixtures_records/`로 옮겨 커밋하거나, 최소 합성 기록을 만든다. 두 E2E 모듈을 `BROWSER_MODULES`에 추가한다. 아래 "놓친 실패 모드"마다 단위 테스트를 하나씩 둔다(각 10~30줄 정도).
- **확신도**: 확인됨(실행 결과).

---

## LOW

### L-1. 이미지 형식 파서에 경계 검사가 없어 손상된 이미지가 500으로 끝남
- **위치**: 600bcae `src/image_ux.py:127-165`(`strip_metadata`), `92-105`(`_jpeg_size`)
- **재현 조건**: PNG 서명 + IHDR 뒤에 2바이트만 붙인 35바이트 파일. JPEG·WebP도 세그먼트 길이가 끝을 넘으면 같다.
- **근거**: `n = struct.unpack(">I", data[i:i + 4])[0]`에서 `struct.error`가 나고, `analyze()`는 `ImageError`·`LLMClientError`만 잡는다. 재현: **HTTP 500**(`TRUNCATED_PNG_STATUS 500`). WebP `VP8X`가 9바이트보다 짧으면 `IndexError`가 난다. JPEG 채움 바이트(0xFF 0xFF)는 잘못 해석된다.
- **수정 방법**: `strip_metadata` 전체를 `try/except (struct.error, IndexError)`로 감싸 `ImageError("이미지 파일이 손상...")`로 바꾼다. 루프마다 `i + 4 <= len(data)`와 `i + 12 + n <= len(data)`를 확인한다.
- **확신도**: 확인됨(재현).

### L-2. 사람 시간 검증은 위쪽 한도만 있어 더 빠른 시간을 지어내도 통과함
- **위치**: 둘 다 `src/challenge.py:452-464`(`human_metrics`, 600bcae 459행). 600bcae `src/first_click.py:145`
- **재현 조건**: 클라이언트가 `t_ms`를 1처럼 작게 보낸다.
- **근거**: `time_ok = ... t <= elapsed + TIME_TOLERANCE_MS`. 서버가 잰 경과보다 **큰** 값만 거절하고, 작은 값(더 빠르게 보이게 만든 값)은 막지 않는다. 재현: 첫 클릭 `t_ms=1` → `first_click_ms=1, time_check="ok"`. 결과 공유 문구에 "0.0초 만에 첫 클릭을 찾았어요"가 실린다. 대시보드 중앙값은 동의한 참여자 5명 이상으로 계산하지만, 참여자는 쿠키 단위라 한 사람이 여럿으로 셀 수 있다. `started_at`이 이미지 로드 전(최대 20초 여유) 서버 시각이라 위쪽 한도도 느슨하다.
- **수정 방법**: 사람·AI를 순위로 비교하지 않는다는 방침이면 지표에 "자기 보고 시간"이라고 표시한다. 정확도가 필요하면 서버가 이미지를 내준 시각(`fc_image`·`challenge_image` 첫 응답 시각)을 시도에 기록하고, `t_ms >= (received_at - image_served_at) - 지연 여유`로 아래쪽 한도를 둔다.
- **확신도**: 확인됨(재현).

### L-3. 공개 대시보드가 참여자 수만큼 쿼리하고, 연결을 반복해서 엶
- **위치**: 600bcae `src/first_click.py:187-188`(참여자마다 `SELECT x, y ...`), `src/ux_dashboard.py:56-70`(테스트마다 `challenge.get`·`stats`가 각각 새 Neon 연결)
- **재현 조건**: 동의한 참여자가 많은 첫 클릭 테스트가 있는 대시보드를 열 때
- **근거**: `pts = {r["id"]: conn.execute("SELECT x, y FROM challenge_events WHERE attempt_id = ? AND seq = 1", ...).fetchone() for r in firsts.values()}`. `_PgConn`은 `_db()`를 열 때마다 `psycopg.connect`(TLS)를 새로 한다.
- **수정 방법**: `LEFT JOIN challenge_events e ON e.attempt_id = a.id AND e.seq = 1` 한 번으로 가져온다. `build()`는 연결 하나로 테스트 전체를 읽는다.
- **확신도**: 추정(성능 영향은 측정 안 함. N+1 구조는 확인).

### L-4. 첫 클릭 테스트 생성·시작이 원자적이지 않음
- **위치**: 600bcae `src/first_click.py:87-104`(중복 확인과 INSERT가 서로 다른 연결), `108-113`(`start_attempt` 뒤에 별도 연결로 `outcome_basis` UPDATE)
- **재현 조건**: 같은 과제로 만들기 요청이 동시에 두 번 들어올 때. 두 번째 UPDATE 전에 실패할 때.
- **근거**: 고유 인덱스가 없어 같은 과제에 열린 테스트가 두 개 생길 수 있다. 시도가 `capture_destination` 기준으로 남을 수 있다.
- **수정 방법**: `challenges(diagnosis_id, task_id, mode) WHERE status='open'`에 부분 고유 인덱스를 두고 `ON CONFLICT`로 처리한다(Postgres·SQLite 모두 지원). `start_attempt`에 `outcome_basis` 인자를 추가한다.
- **확신도**: 확인됨(코드).

### L-5. 한도의 시간 창이 기능마다 다름
- **위치**: 600bcae `src/image_ux.py:189-192`(최근 24시간 이동 창, 문구는 "내일 다시"), `src/cloud_runner.py:422-427`(진단은 한국 날짜), `src/challenge.py:332-342`(챌린지 시도는 24시간 이동 창)
- **근거**: 같은 화면에서 "한국 시간 0시에 다시 채워집니다"(진단)와 "내일 다시 해 주세요"(이미지)가 서로 다른 기준이다.
- **수정 방법**: 이미지 분석도 KST 날짜로 세거나, 문구를 "24시간 안에 10번"으로 고친다.
- **확신도**: 확인됨(코드).

### L-6. `/challenges` 목록이 두 모드를 섞어 30개만 가져옴
- **위치**: 600bcae `src/web_app.py:1354-1366`, `src/challenge.py:289-293`
- **근거**: `list_open(limit=30)`이 첫 클릭 테스트까지 함께 가져온 뒤 화면에서 나눈다. 첫 클릭 테스트가 많으면 60초 챌린지가 목록에서 밀린다. 기능이 꺼져 있어도(이미 만든 행이 있으면) 같다.
- **수정 방법**: 모드별로 따로 조회한다(`list_open(mode=...)`).
- **확신도**: 확인됨(코드).

### L-7. 운영 커밋에서도 계속 실패하는 테스트가 있어 "전체 통과"라는 근거가 성립하지 않음
- **위치**: 둘 다 `tests/test_deploy.py:114`. 처리방침 개정(45ff68b, D-055) 뒤 문구가 사라졌다.
- **근거**: `for text in (..., "다른 이용자에게도 보입니다", ...): self.assertIn(text, body)`가 65c87cc 스크래치 복사본과 600bcae 둘 다에서 실패한다(`1 failed, 5 passed`). 늘 빨간 테스트가 있으면 새 회귀가 묻힌다.
- **수정 방법**: 처리방침의 현재 문구에 맞게 기대값을 고친다(고치기 전에 처리방침에 해당 고지가 실제로 빠져도 되는지 확인).
- **확신도**: 확인됨(실행).

### L-8. 60초 챌린지의 "익명 통계" 동의와 공개 대시보드 집계가 기능 플래그 밖에 있고, 처리방침에 없음
- **위치**: 600bcae `templates/challenge_intro.html`(새 `share_stats` 체크박스), `src/ux_dashboard.py:26-53`(`path_stats` 공개), `templates/privacy.html`(통계 공개 언급 없음)
- **근거**: D-059 원칙은 "새 수집 항목이 있는 기능은 처리방침 반영 전까지 운영에서 꺼 둔다"인데, 60초 챌린지의 익명 통계 동의와 대시보드 집계는 배포하자마자 켜진다. 선택 동의와 5명 기준이 있어 위험은 낮지만, 처리 목적(집계 공개)이 처리방침에 없다.
- **수정 방법**: 처리방침 개정에 "익명 통계(선택)"를 넣거나, 개정 전까지 `share_stats` 체크박스와 대시보드 사람 집계를 `feature_on("first_click")`과 같은 플래그로 묶는다.
- **확신도**: 확인됨(grep).

### L-9. 기능 플래그 기본값이 `VERCEL` 변수 유무에 달려 있어 Docker·waitress로 운영하면 켜짐
- **위치**: 600bcae `src/web_app.py:2709-2711`
- **근거**: `return name in listed or not os.environ.get("VERCEL")`. 저장소에는 `Dockerfile`과 `src/serve.py`(D-039)가 있다. 그 경로로 운영하면 처리방침이 승인되기 전인 이미지 분석·첫 클릭이 켜진다.
- **수정 방법**: `DETOUR_FEATURES`가 없으면 운영 판단(`VERCEL_ENV=production` 또는 `access.enabled()`)일 때 꺼짐을 기본으로 하고, 로컬 도구에서만 켠다.
- **확신도**: 확인됨(코드). 실제로 Docker 운영을 하는지는 모름.

### L-10. `scripts/qa_prod_smoke.py`의 "비용 없음" 설명이 정확하지 않음
- **위치**: 600bcae `scripts/qa_prod_smoke.py:1-3, 15-18, 54-60`
- **근거**: GET만 하더라도 `_NO_SYNC`가 아닌 경로(`/`, `/diagnoses`, `/explore`, `/s/badtoken` 등)는 운영에서 인스턴스마다 Blob 목록 조회를 일으킨다. 데스크톱·모바일 페이지 24개와 링크 80개를 한 번에 연다. Blob이 정지되었거나 한도에 가까울 때 실행하면 고급 작업을 쓴다.
- **수정 방법**: 설명을 "Blob 목록 조회가 생길 수 있음"으로 고치고, 장애·한도 근처에서는 실행하지 않는다는 주의를 붙인다. 링크 검사는 `HEAD` + `_NO_SYNC` 경로 위주로 줄인다.
- **확신도**: 확인됨(코드).

---

## INFO

- **I-1** 새 테이블 `image_analyses`는 마이그레이션이 아니라 프로세스마다 처음 쓸 때 `CREATE TABLE IF NOT EXISTS`로 만든다(600bcae `src/image_ux.py:26-31, 169-178`. 60초 챌린지도 같은 방식). 따라서 배포 전 별도 마이그레이션은 필요 없다. 다만 Neon에서 콜드스타트 두 개가 동시에 처음 만들면 `pg_type` 고유 제약 오류가 날 수 있고(Postgres의 알려진 경합), 스키마 이력이 남지 않는다. → 배포 때 한 번 미리 만들거나 `schema_migrations` 방식으로 옮긴다. (추정)
- **I-2** `src/ux_dashboard.py:4-5` 문서는 "개인 결과·클릭 기록은 여기서 내보내지 않는다"고 하지만, `first_click.stats()`는 동의자의 개별 클릭 좌표를 점으로 공개한다(`points`). 동의 문구("누른 위치 분포")와는 맞으므로 문서만 고치면 된다. (확인됨)
- **I-3** `_CREATE_LOCK`(600bcae `web_app.py:718`) 안에서 `start_blocked_reason`이 `store.list(500)`·`list(2000)`를 부르고, `CloudStore.load`가 진행 중인 진단마다 Sandbox 상태를 조회할 수 있다. 주석과 달리 "짧은 구간"이 아닐 수 있어, fluid compute에서 같은 인스턴스의 새 진단 요청을 직렬화한다. → 잠금 안에서는 `list_recorded`(파일만)를 쓴다. (추정)
- **I-4** Cron 비밀값 비교가 `!=`다(600bcae `web_app.py:1380`, 기존). `secrets.compare_digest`를 권장한다. (확인됨)
- **I-5** `fc_result`(600bcae `web_app.py:2882-2888`)가 챌린지 모드를 확인하지 않아 60초 챌린지 시도 ID로도 첫 클릭 결과 화면이 그려진다(본인 시도만 볼 수 있어 노출은 없음). `_challenge_or_404(cid, mode=first_click.MODE)`를 쓴다. (확인됨)

---

## 테스트

> 요청서의 "D-059 기존 테스트 166개·Chromium E2E 15개"는 커밋 메시지(d9ad533·600bcae)와 `docs/TEST_REPORT.md`에서 찾지 못했다. D-059 작업 보고 때 실행한 범위(일부 모듈)의 수로 보이며, 정확한 범위는 **확인 불가**다. 아래는 저장소 전체 기준 수다.

### 수(600bcae, `pytest --collect-only -q`, cwd `C:/DetourAI/prjprd-d059`)
- **수집 543개**: `unit` 390 / `browser` 152 / `live` 1(`DETOUR_LIVE` 없으면 skip). 마커는 `tests/conftest.py`가 모듈 이름으로 붙인다.
- **Chromium/Playwright**: conftest가 `browser`로 분류한 152개(관찰기·실행기·화면 E2E. 일부 혼합 모듈은 모든 테스트가 브라우저를 띄우지는 않음) + **잘못 `unit`으로 분류된 새 E2E 7개**(`test_user_scenarios_e2e` 2, `test_ux_features_e2e` 5). 대략 159개다.
- **D-058/D-059 관련**: `test_quota_policy` 7(pgserver + 로컬 DirBlob 대기열, Sandbox는 가짜), `test_user_scenarios_e2e` 2(Chromium), `test_ux_features_e2e` 5(Chromium), `test_job_queue` 17(수정), `test_challenge` 4(수정).

### 실행 결과
| 실행 | 결과 |
|---|---|
| `C:/DetourAI/prjprd-d059`에서 `pytest -q -m unit`(fake LLM) | 390개 선택 → **364 passed / 25 skipped / 1 failed**(`test_deploy`, L-7), 186초. 25개 skip은 gitignore된 실제 기록이 없어서다(M-6) |
| 같은 커밋의 스크래치 복사본(+실제 기록 4폴더 복사)에서 `test_ux_features_e2e`·`test_user_scenarios_e2e`·`test_quota_policy`·`test_job_queue`·`test_deploy` | **36 passed / 1 failed**(`test_deploy`). D-058/059 테스트는 모두 통과 |
| `test_challenge.py` 5회 반복(스크래치 복사본) | **5/5 통과**(4개씩, 회당 27~33초) |
| 고치기 전(45ff68b) `test_challenge.py` 반복 + 계측 | 8/8 통과. 서버 경과 **2,584~2,789ms**, 통과에 필요한 최소값 1,900ms |
| 65c87cc 스크래치 복사본 `test_deploy.py` | 1 failed / 5 passed(운영 커밋에서도 실패) |
| 리뷰용 재현 테스트 8개(스크래치) | 모두 통과. H-2·H-3·M-1·M-2·L-1·L-2 재현 |

테스트를 돌린 뒤 `git -C C:/DetourAI/prjprd-d059 status --short`의 출력은 **비어 있었다**(작업 트리에 남은 파일 없음). 포트 충돌은 없었다(테스트 서버가 모두 포트 0을 씀).

### (a) 60초 챌린지 간헐 실패 수정(d9ad533)
- **원인**: 고치기 전 테스트는 `t_ms`를 900→1500→2700→**3900**으로 지어내 사람 속도를 기다리지 않고 바로 보냈다. 서버는 끝낼 때 `end_t(3900) <= server_ms + 2000`을 확인하므로, **서버 경과가 1.9초보다 짧으면** 시간 검증이 실패하고 `human_first_click_time`이 `None`이 되어 `assertEqual(..., 900)`이 깨진다. 이 PC에서 잰 서버 경과는 2.58~2.79초라 여유가 0.7~0.9초뿐이었다. 요청 7개 + Postgres 처리가 1.9초 안에 끝나는 빠른 실행(따뜻한 DB, 빠른 PC)에서 실패한다. 429 재시도로 1.05초를 쉬면 통과하던 것도 같은 이유다.
- **수정이 원인을 없앴는가**: **없앴다(좁힌 것이 아님).** `started = time.monotonic()`을 시작 POST의 **응답 뒤**에 잡으므로 서버의 `started_at`보다 늦다. `at(t)`가 클라이언트 경과 ≥ t를 보장하므로 서버 경과 ≥ 클라이언트 경과 ≥ t다. 따라서 `end_t ≤ server_ms`가 항상 성립하고 2초 허용치가 그대로 남는다. 초당 5회 제한도 계산상 첫 1초 창에 4회라 걸리지 않는다. 남은 위험은 벽시계(`datetime.now`)와 `monotonic`이 2초 넘게 어긋나는 경우(NTP 역보정)뿐이다. 대신 테스트가 최소 3.9초를 잠으로 쓴다.
- **gate 관점(테스트만 고친 수정)**: 이 테스트는 "정상 사람 시간이 거절되는" 회귀를 수정 후에는 결정적으로 잡는다(P(fail|회귀) ≈ 1, 이전에는 같은 실패가 잡음과 섞였음). 반대 방향 회귀, 즉 시간 검증이 꺼져 항상 `ok`가 되는 경우는 **수정 전후 모두 잡지 못한다**(P = 0). 저장소 전체에 `time_check == "failed"`를 확인하는 테스트가 하나도 없다. → `t_ms`가 서버 경과보다 3초 이상 앞서면 `failed`가 되는지 보는 음성 테스트를 추가한다(60초 챌린지·첫 클릭 각 1개).
- **서버 시간 검증 자체**: 위쪽 한도만 있다(L-2). 클라이언트가 보낸 시간이 빠른 쪽으로 조작되는 것은 막지 못하고, `started_at`이 이미지 로드 전 시각이라 위쪽 한도도 최대 20초 느슨하다. 현재 용도(순위 없는 참고 비교, "측정 방식 다름" 표시)에서는 받아들일 수 있다. 다만 공유 문구·대시보드 중앙값에는 "자기 보고 시간"이라고 밝히는 것이 맞다.

### (b) D-058/D-059 테스트가 덮는 것 / 놓치는 것
**덮는 것**
- 비회원 3회·회원 30회(계정 단위), 결과 없는 진단(접속 차단·시스템 오류·과제 0개 중단) 복구, 결과가 1개라도 있으면 1회 차감, 이어서 수행은 다시 세지 않음, KST 날짜 바뀜, 실패 반복 상한(한도×2), 전체 예산에 실패 포함(`test_quota_policy`, 실제 Postgres)
- 동시 3건 + 4번째 대기 → 자리 나면 자동 시작, 같은 브라우저 4번 동시 클릭 → 1건(한 프로세스 안), Sandbox 시작 실패가 다른 사용자에게 번지지 않음
- 진단 준비 실패 원인 화면(403/500, 실제 Chromium), 60초 챌린지 데스크톱·모바일 플레이·삭제·공개 취소 후 닫힘
- 빠른 UX 점검 표시·근거 칸, 대시보드 공개 전용·공개 취소 후 404·소유자는 열림·5명 미만 비공개, 첫 클릭 만들기·플레이·정답 미노출·결과 위치, 이미지 업로드(PNG tEXt 제거·미리보기·결과·삭제·SVG 415·4MB 초과 413·동의 없음 400·1MB 초과 정상 이미지), 홈 3가지 시작 방법, 375/390px 가로 넘침

**놓치는 것(운영 실패 모드)**
- **Blob 장애·push 실패**: 핫픽스 테스트(`test_storage_outage.py`)는 600bcae에 없다(H-1). 장애 중 공개 취소·공유 해제·검토 쓰기(C-1)는 어느 브랜치에도 테스트가 없다.
- **여러 인스턴스**: `_CREATE_LOCK`·이미지 한도·첫 클릭 생성의 인스턴스 간 경합(M-3, H-2, L-4). 모든 동시성 테스트가 한 프로세스 안의 스레드다.
- **쿠키 없는 클라이언트**: 진단·이미지 한도 우회(H-2, M-3).
- **Vercel 플랫폼 한도**: 응답 4.5MB(M-1), `maxDuration` 300초 vs LLM 375초(M-2). 로컬 werkzeug 서버로는 드러나지 않는다.
- **실제 OpenAI 실패 경로**: 이미지 분석의 `LLMClientError`(502)·`LLMBudgetError`·프로세스 누적 상한(M-2). E2E는 fake만 쓴다.
- **이미지 형식**: JPEG(EXIF APP1 제거)·WebP(EXIF/XMP 청크·VP8X 플래그) 제거 경로와 손상 파일(L-1)이 테스트되지 않는다. PNG tEXt만 확인한다.
- **기능 플래그 꺼짐**(`VERCEL=1`, `DETOUR_FEATURES` 없음): 이미지·첫 클릭 경로 404, 홈·커뮤니티 칸에서 숨김. 운영 기본값인데 테스트가 없다.
- **보존 삭제**: Cron이 `image_analyses`를 지우는지 확인하지 않는다(응답 키 `image_analyses`도 확인 안 함).
- **권한**: viewer의 publish·fc_new(H-3). 공유 링크(`/s/<token>`) 소지자가 대시보드·첫 클릭 만들기에 접근하지 못하는지(현재 동작은 맞음, 테스트 없음).
- **Postgres**: D-059 E2E는 pgserver로 돌아 Neon과 같은 SQL 경로를 지난다(좋음). 다만 실제 기록 파일이 없으면 전부 skip된다(M-6).

---

## 확인했고 문제없던 것
- **이미지 형식 확인**: 앞 바이트(PNG·JPEG·WebP)로만 판단하고 Content-Type·확장자를 믿지 않는다. 미리보기 `data:` MIME도 판별 결과를 쓴다 → SVG/스크립트 주입이 막힌다(E2E가 SVG 415 확인). CSP `img-src 'self' data: https:`라 미리보기가 표시된다.
- **압축 폭탄**: 서버는 픽셀을 디코딩하지 않는다(PIL 없음). 가로·세로 200~8000px는 헤더로 확인한다.
- **메타데이터 제거**: PNG는 필수 청크와 일부 보조 청크만 남기고 tEXt·zTXt·iTXt·eXIf·tIME를 지운다. JPEG는 APP1(EXIF/XMP)·APP13(IPTC)·COM·APP3~15(APP14 제외)를 지운다. WebP는 EXIF·XMP 청크와 VP8X 플래그를 지운다. `store=False`는 실제 호출 인자에 들어간다(재현에서 확인).
- **이미지 저장 안 함**: 파일·Blob·DB에 저장하지 않는다. 500KB가 넘는 업로드는 Werkzeug가 이름 없는 임시 파일로 두었다가 닫을 때 지운다. 결과 글만 `image_analyses`에 owner별로 저장하고, `get`·`delete`가 owner를 확인한다(ID는 `ia_` + 64비트 난수). `get`·`mine`은 Cron 전에도 30일 지난 행을 숨긴다. Cron이 `image_ux.purge`를 부른다.
- **이미지 경로만 4MB까지 받기**: Flask 3.1.3의 요청별 `max_content_length`로 동작한다. 앱 전체 1MB는 그대로다. 413 처리기는 이미지 화면에서만 맞춤 안내를 보여 준다.
- **AI 출력 처리**: `_clean()`이 길이·개수·비율 범위를 다시 맞추고 글자로만 렌더링한다(autoescape). 새 템플릿에 `|safe`·`innerHTML` 주입이 없다. 빠른 점검의 "개선 코드"에 들어가는 사이트 글자도 escape된다.
- **첫 클릭 테스트 보안**: 플레이 화면에 정답 좌표가 없다(E2E가 확인). 정답 판정은 서버가 한다. `record_click`은 `UPDATE ... WHERE status='active'` + rowcount로 한 번만 받는다. `fc_image`는 요청마다 본인 시도·열림 상태·Neon 공개 여부를 확인하고 `private, no-store`를 붙인다.
- **대시보드 권한**: 소유자가 아니면 파일 공개(`can_view_diag`)와 **Neon `is_public`**을 둘 다 요구한다 → 공개 취소가 바로 반영되고, 공유 링크(`/s/<token>`) 소지자는 대시보드를 열 수 없다. 사람 집계는 동의자 5명 이상일 때만, 사람마다 첫 시도만 센다. `/d/<id>`보다 넓게 노출하는 정보는 없다.
- **공유 링크**: `secrets.compare_digest`, 토큰 32~128자. 공유 링크로는 쓰기(`write=True`)·대시보드·첫 클릭 만들기에 닿지 않는다. 해제는 같은 인스턴스에서는 바로 반영된다(인스턴스 사이 전파는 C-1).
- **SSRF**: `create_diagnosis`는 여전히 `observer.validate_url` → `_unsafe_url_reason`(browser_safety)을 한도 확인보다 먼저 한다. D-058/059는 사용자 URL을 서버가 가져오는 새 경로를 추가하지 않는다.
- **DB 호환**: 새 SQL은 `?` 자리표시자만 쓰고 `%`·`LIKE` 리터럴이 없다(`_PgConn`의 단순 치환과 맞음). `fetchone()[0]`은 `_PgRow`가 지원한다. 실제 Postgres(pgserver E2E)와 SQLite(재현 테스트) 둘 다에서 동작한다. 기존 행은 `mode='agent_first'`이므로 새 모드 필터가 기존 챌린지를 깨지 않는다.
- **D-058 차감·복구**: 매번 기록에서 다시 계산하므로 복구가 두 번 되거나 다른 사람에게 번지지 않는다. 이어서 수행은 `cloud_started_day`를 유지해 다시 세지 않는다. 장애로 접수가 실패하면 `cloud_started_day`가 생기지 않아 차감되지 않는다(핫픽스와 맞물림).
- **서버리스 호환**: 새 백그라운드 스레드가 없고(LLM deadline 스레드는 기존 것), 새 파일 쓰기가 없다(모두 Neon). 새 모듈 사이에 순환 import가 없고, Sandbox `code_tarball`에 들어가도 무거운 의존성이 없다.
- **gate 변경**: `test_job_queue`의 `DETOUR_MAX_ACTIVE=1` 고정과 기대 문구 변경은 D-058 결정(기본 3, 결과 있는 진단만 셈)에 근거한 것이다. 기본 3은 `ParallelQueueTest`가 따로 검증한다 → 근거 없는 완화가 아니다.

---

## 검증 방법(재현 위치)
- 재현 테스트: `docs/audits/gstack/evidence/review_repro.py`(리뷰 당시 임시 폴더의 `repro/test_repro_review.py` 사본. 임시 PROJECT_ROOT, SQLite, fake LLM 또는 가짜 `openai.OpenAI` 클래스. 네트워크 없음. 600bcae 코드 기준이라 그 커밋에서 실행)
- 600bcae 스크래치 복사본: `.../scratchpad/wt600`(`git archive 600bcae` + 메인 작업 트리의 실제 기록 4폴더를 **읽기 전용으로 복사**), 65c87cc 복사본: `.../scratchpad/wt65`
- 병합 충돌 확인에 쓴 `git merge-tree --write-tree`는 공유 저장소의 `.git/objects`에 느슨한 객체만 남긴다(ref·작업 트리 변경 없음, gc 때 정리됨).
- 운영 사이트·Vercel·Blob·OpenAI에는 요청을 보내지 않았다.
