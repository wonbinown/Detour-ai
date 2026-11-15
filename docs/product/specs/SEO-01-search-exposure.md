# SEO-01 — 검색 노출 기본기 (BACKLOG B-22, D-054)

## 문제
- 네이버 서치어드바이저 기준 최근 30일 노출 2회·클릭 1회(2026-11-08 갱신 화면). [확인: 사용자 제공 화면]
- 사이트맵에 4개 주소(`/`, `/sites`, `/privacy`, `/terms`)만 있었다. 그중 `/sites`는 로그인 전용이라 검색엔진은 404를 받는다. 11-08에 공개한 커뮤니티 글·공개 진단 사이트 기록은 없었다. [확인: `src/web_app.py` sitemap_xml]
- RSS는 고정 소개 한 건뿐이라 새 글을 알리지 못했다. [확인]
- 모든 페이지의 description이 같은 문장이고, 대표 주소(canonical)·공유 정보(og:)가 없었다. [확인: `templates/base.html`]
- 이 작업만으로 검색 순위가 오른다는 근거는 없다. 수집될 기회를 만드는 기본기다. [가설]

## 범위
하는 것
- 사이트맵: 로그인 없이 열리는 고정 페이지 + 공개·게시된 커뮤니티 글 + 공개 진단이 하나 이상 있는 사이트 기록(`/explore/<사이트>`). lastmod는 실제 수정·공개 시각.
- RSS: 최근 공개·게시 글 20개(제목·주소·요약·유형·게시 시각).
- 모든 페이지: `link rel=canonical`(검색어·쪽 번호 제외 경로), `og:type/title/description/url/site_name/locale`, `twitter:card`.
- 페이지별 description: 글(요약), 사이트 기록(사이트 이름·도메인·설명), 커뮤니티 목록, 사이트 탐색 목록.

하지 않는 것
- 개별 진단 화면(`/d/<id>`)을 사이트맵에 넣기: 공개 색인과 진단 파일(Blob)의 공개 상태가 어긋나면 404 주소를 알리게 된다. 사이트 기록 페이지에서 링크로 들어간다.
- og:image(대표 이미지): 만들 이미지가 없다. 진단 스크린숏은 다른 사이트 화면이라 쓰지 않는다.
- 비공개 페이지 noindex, 구조화 데이터(JSON-LD), 글 작성(콘텐츠) — 별도 항목.
- 서치어드바이저·서치콘솔 제출: 배포 후 사람이 한다(배포는 이 작업 범위 밖).

## 사용자 흐름
화면 변경 없음. 검색엔진 → `/robots.txt` → `/sitemap.xml`·`/rss.xml` → 공개 글·사이트 기록 페이지.

## 수용 기준
| ID | 기준 | 자동 테스트 |
|---|---|---|
| AC-1 | 사이트맵에 고정 페이지 6개와 공개·게시된 글이 모두 들어간다 | `test_seo::test_sitemap_lists_public_posts_and_sites_only_and_every_url_opens` |
| AC-2 | 초안·검토 중 글, 비공개 진단만 있는 사이트, 로그인 전용 `/sites`는 사이트맵에 없다 | 같은 테스트 |
| AC-3 | 사이트맵의 모든 주소는 로그인하지 않은 방문자에게 200이다 | 같은 테스트 |
| AC-4 | RSS 항목은 최근 공개 글(최신이 처음)이고 비공개 글은 없다 | `test_seo::test_rss_has_recent_public_posts` |
| AC-5 | 커뮤니티 저장소를 못 읽어도 사이트맵(고정 페이지)·RSS(소개 한 건)는 200이다 | `test_seo::test_feeds_survive_store_failure` |
| AC-6 | 글 페이지의 description·og:description은 글 요약, og:type=article. 목록·사이트 기록 페이지는 서로 다른 description. canonical·og:url은 검색어 없는 경로 | `test_seo::test_pages_have_own_description_canonical_and_og` |

## 실패·빈 상태
| 상태 | 결과 |
|---|---|
| 공개 글 0개 | 사이트맵은 고정 페이지만, RSS는 서비스 소개 한 건 |
| 저장소 오류 | 위와 같음 + 서버 로그 |

## 데이터·API
- 읽기만 한다: `hub_posts`(visibility='public' AND status='published'), `hub_reports`(visibility='community'). 새 표·새 파일 없음.
- `community_hub.public_posts()`, `community_hub.public_sites()`.
- 대표 주소의 기준은 기존 `DETOUR_SITE_URL`(없으면 요청 주소).

## 지표
서치어드바이저·서치콘솔의 수집 페이지 수, 노출 수(배포 후 2~4주 비교).

## 위험
- 공개 글이 많아지면 사이트맵이 커진다: 5만 주소 전까지는 한 파일로 충분하다.
- 사이트맵·RSS 요청마다 커뮤니티 저장소를 읽는다(Neon). Blob 동기화 대상이 아니다(`_NO_SYNC` 유지) → Blob 한도에 영향 없음.

## 결정
D-054.
