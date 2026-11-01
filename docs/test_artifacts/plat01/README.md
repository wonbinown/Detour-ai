# PLAT-01 로그인 모드 캡처 (D-034)

실제 `data/`의 사본에 로그인 모드(`DETOUR_AUTH=on`, `DETOUR_LLM_PROVIDER=fake`) 서버를 띄워(포트 5092) 찍었다. 계정(`a@example.com`, `op@example.com`)은 그 사본의 DB에만 있다.
- `login_*`, `signup_1440`: 로그인·가입 화면
- `home_new_user_1440`, `projects_new_user_1440`: 새 사용자에게 기존 로컬 기록이 보이지 않음(AC-5)
- `local_records_preview_1440`: 운영자의 로컬 기록 미리보기(AC-6)
- `operator_linked_runs_1440`: 연결 뒤 ‘이 컴퓨터’ 공간의 기존 기록
- `home_operator_*`, `runs_operator_*`: 공간 선택·로그아웃이 있는 사이드바(모바일은 메뉴 서랍)
