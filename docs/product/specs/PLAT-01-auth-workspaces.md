# PLAT-01 계정·작업 공간·역할·로컬 기록 연결

설계 출처: `docs/platform/COMMUNITY_DATA_PLATFORM.md` 3·5·14·15·16절, `docs/product/BACKLOG.md` 4절. 결정: D-034.

## 문제
여러 사람이 같은 서버를 쓰면 지금은 모든 진단·실행 기록·스크린샷이 누구에게나 보인다. 사람마다·팀마다 기록을 나눠야 다음 단계(사이트 카탈로그, 공동 연구, 데이터 제공)를 시작할 수 있다. [확인] 현재 `ws_local/user_local`은 인증이 아니다(`platform_db._seed_local`).

## 범위
**한다**
- 로그인 모드 스위치 `DETOUR_AUTH=on`. 기본(off)은 지금과 똑같은 로컬 도구다. 로그인 화면이 없고 모든 기록이 ‘이 컴퓨터’ 공간에 있다.
- 로컬 계정: 이메일 + 비밀번호(Werkzeug scrypt 해시). 가입하면 개인 작업 공간 ‘내 작업 공간’이 생기고 owner가 된다.
- 세션 쿠키: 서명, HttpOnly, SameSite=Lax. `DETOUR_SECRET_KEY`가 없으면 로그인 모드로 시작하지 않는다.
- 쓰기 요청의 같은 출처 검사(Origin, 없으면 Referer).
- 작업 공간 전환. 서버가 membership을 확인하고, 화면 왼쪽 위에 현재 공간을 보인다.
- 역할: owner·admin·editor는 진단 실행·세트·검수를 쓸 수 있다. viewer는 읽기만 한다.
- 소유 판단: 새 진단에 `workspace_id`를 기록한다. 실행 기록·관찰 화면·과제 세트·프로젝트는 연결된 진단을 따라 공간이 정해진다. 기존 기록과 연결 없는 실행은 ‘이 컴퓨터(ws_local)’ 소속이다.
- 로컬 기록 연결: `DETOUR_LOCAL_OPERATORS`(쉼표로 나눈 이메일)에 든 계정만 미리보기(프로젝트·진단·실행 수)를 보고, ‘이 컴퓨터’ 공간에 owner로 참여할 수 있다. 원본 ID·파일은 바뀌지 않는다.
- 감사 기록: 가입·로그인 실패·로그인·로그아웃·공간 전환·로컬 기록 연결을 남긴다. 비밀번호·쿠키 값은 남기지 않는다.

**하지 않는다(다음 티켓)**
- 이메일 인증·비밀번호 재설정 메일(메일 발송 수단 없음), 외부 로그인 제공자, 팀 초대(PLAT-02 2단계·F22), 탈퇴, 구성원 관리 화면.
- 로그인 모드에서 예전 단일 과제 흐름(`/analyze`, `/run-task`)과 JSON API(`/api/*`)는 열지 않는다(404). 공간 소유를 기록하지 않는 경로라서다.

## 사용자 흐름
1. 로그인 모드에서 아무 화면이나 열면 `/auth/login?next=…`로 간다.
2. 계정이 없으면 ‘가입’으로 가서 이름·이메일·비밀번호(10자 이상)를 넣는다. 가입하면 바로 로그인되고 개인 공간으로 들어간다.
3. 사이드바 위에 ‘현재 작업 공간’과 공간 선택이 보인다. 공간을 바꾸면 그 공간의 진단·기록·프로젝트만 보인다.
4. 운영자는 사이드바 아래 ‘이 컴퓨터의 기록’에서 미리보기를 보고 ‘연결’을 누른다. 이후 공간 목록에 ‘이 컴퓨터’가 생긴다.
5. ‘로그아웃’을 누르면 세션이 지워지고 로그인 화면으로 간다.

## 수용 기준 (테스트: `tests/test_auth.py`)
- AC-1 로그인 모드 끄기(기본): 로그인 화면 없이 기존 화면이 그대로 열린다(전체 기존 테스트 통과). → `test_auth_off_keeps_local_mode`
- AC-2 비밀번호는 평문이 아닌 scrypt 해시로만 저장되고, 틀리면 로그인되지 않으며, 같은 오류 문구가 나온다. → `test_signup_hashes_password_and_login`
- AC-3 로그인하지 않으면 데이터 화면(진단·프로젝트·과제 기록·공동 연구·데이터 제공)은 로그인으로 보내고, 정적 파일·로그인·가입·소개(홈·방법과 한계)·승인된 사이트 목록·사이트 개요·공개 사례는 열린다. 비회원 홈에는 누구의 기록도 보이지 않는다(D-041). → `test_gate_redirects_to_login`, `tests/test_guest_access.py`
- AC-4 다른 공간의 진단·실행 기록·스크린샷·관찰 화면·과제 세트·프로젝트는 404(존재 누출 없음)이고, 목록·홈·재생에도 나오지 않는다. → `test_other_workspace_is_invisible`
- AC-5 첫 가입자에게 기존 로컬 기록이 자동으로 귀속되지 않는다. → `test_first_user_gets_no_local_records`
- AC-6 운영자가 아닌 계정은 로컬 기록 연결을 할 수 없고, 운영자가 연결하면 ‘이 컴퓨터’ 공간의 기존 ID가 그대로 보인다. → `test_local_records_link_by_operator_only`
- AC-7 viewer는 진단 만들기·시작·검수·세트 쓰기가 403이다. → `test_viewer_cannot_write`
- AC-8 Origin/Referer가 다른 쓰기 요청은 403이다. → `test_cross_origin_post_rejected`
- AC-9 다른 공간 ID로 공간을 바꾸려 하면 거절되고 현재 공간이 그대로다. → `test_switch_requires_membership`
- AC-10 `DETOUR_SECRET_KEY` 없이 로그인 모드를 켜면 앱이 시작을 거부한다. → `test_auth_requires_secret`

## 실패·빈 상태
- 이메일·비밀번호가 틀림: 「이메일 또는 비밀번호가 맞지 않습니다」(어느 쪽인지 알리지 않음).
- 이미 가입한 이메일: 「이미 가입한 이메일입니다. 로그인해 주세요」.
- 공간에 기록이 없음: 기존 빈 상태 그대로(홈 「아직 진단한 사이트가 없습니다」).
- 권한 없음(viewer 쓰기): 403 화면 「이 작업 공간에서 이 일을 할 권한이 없습니다」.

## 데이터·API
- `data/detour.db` 마이그레이션 2: `auth_identities(user_id, provider='local', subject=소문자 이메일, password_hash, created_at)`, `audit_events`. `users`·`workspaces`는 그대로 쓴다(공간 종류는 id 접두어로 구분하지 않고 `ws_local`만 특별 취급).
- 진단 파일 `diagnosis.json`에 `workspace_id`를 기록한다. 새 진단만 해당하고 기존 파일은 고치지 않는다(없으면 ws_local).
- 프로젝트 ID: ws_local은 지금 그대로 `project_id_for(origin)`. 다른 공간은 `…-<공간 해시 4자리>`를 붙여 같은 사이트라도 분리한다.
- 경로: `GET/POST /auth/login`, `GET/POST /auth/signup`, `POST /auth/logout`, `POST /workspaces/switch`, `GET/POST /settings/local-records`.

## 위험
- 세션 탈취: HttpOnly·SameSite=Lax. 운영 배포 시에는 HTTPS·`SESSION_COOKIE_SECURE`가 필요하다(배포는 B-09, 이번 범위 아님).
- 무차별 대입: 이번에는 계정·IP 제한을 두지 않는다. 감사 기록만 남긴다. 공개 배포 전 차단 조건으로 BACKLOG에 남긴다.
- 사용자 DB는 색인이 아니라 원본이다: `detour.db`를 지우면 계정이 사라진다. 백업·복원 시험은 T71.

## 결정
D-034(이 정의서와 함께 기록).
