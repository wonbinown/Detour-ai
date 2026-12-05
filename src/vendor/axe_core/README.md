# axe-core (고정 버전, 수정하지 않은 원본)

- 이름·버전: axe-core 4.14.1 (npm 공개 2026-11-16)
- 출처: https://registry.npmjs.org/axe-core/-/axe-core-4.14.1.tgz 의 `package/axe.min.js`, `package/LICENSE`, `package/LICENSE-3RD-PARTY.txt`
- npm 무결성 값(내려받은 묶음과 대조함): `sha512-FHfa+lmNjQZfJz1q8wKqIDwC6DExcHt/pkjNQb09a3NPjCKg2rhu5qb2S4r76ASyFNNtuFooJpZe37OgudVGtQ==`
- `axe.min.js` sha256: `29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c` (`src/ui_audit.py`가 읽을 때 대조한다. 다르면 검사를 하지 않는다)
- 라이선스: Mozilla Public License 2.0 (`LICENSE`). 파일을 고치지 않고 그대로 함께 배포한다. 고치면 MPL 2.0에 따라 고친 소스를 공개해야 한다.
- 쓰는 곳: `src/ui_audit.py` — 관찰 단계(Sandbox 안의 Chromium)에서 공개 첫 화면에만 실행한다. 웹 서버 화면에는 넣지 않는다.
- 올릴 때: 새 버전이 공개되고 2주 이상 지난 것만 쓴다. 무결성 값을 대조하고, 위 sha256과 `src/ui_audit.py`의 `AXE_SHA256`을 함께 바꾼다.
