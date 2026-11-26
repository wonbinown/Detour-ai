"""사람이 먼저 만드는 챌린지(CHALLENGE-03, D-083).

만든 사람이 실제 사이트에서 길을 찾으며 찍은 화면 2~8장을 순서대로 올리고, 화면마다 다음에 누른 곳을 네모로, 마지막 화면에는
답이 보이는 곳을 네모로 표시한다. 플레이는 기존 챌린지와 같은 엔진(challenge.record_events)을 쓴다: 화면마다 'go' 네모를 누르면
다음 화면, 마지막 화면에 닿으면 도착. AI 시도는 없어도 된다(선택: 'AI도 해 보기'가 같은 과제로 진단을 만든다).

제출하면 바로 공개한다(D-093: 운영팀 승인 대기를 없앰). 개인정보 확인 체크·하루 제출 수·신고→운영팀 숨기기로 관리하고,
챌린지 화면은 광고·검색 색인 대상이 아니다(AD_ENDPOINTS 밖). 이미지는 객체 저장소(Neon 파일 저장소/S3, 로컬은 DB 표)에 두고,
만든 사람이 지우면 함께 지운다. 이미지 정보(EXIF 등)는 브라우저가 다시 그려 저장하면서 한 번, 서버가 strip_metadata로 한 번 더 지운다.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from . import browser_safety, challenge, community_hub, image_ux, neon_store, object_store, task_validator
from .challenge import ChallengeError

MODE = "human_first"
MIN_PAGES, MAX_PAGES = 2, 8
MAX_IMAGE = 1_500_000            # 한 장(브라우저가 줄여서 보낸 뒤)
MAX_COVER = 400_000              # 카드 썸네일(선택)
MAX_META = 20_000                # 표시 JSON 길이
MIN_BOX = 12                     # 네모 한 변 최소(원본 픽셀)
DAILY_SUBMITS = 5                # 한 사람·하루 새로 만들기
NOTE_MAX = 60
REJECT_MAX = 300
REPORT_REASONS = {"personal_info": "개인정보가 보입니다", "wrong": "길이나 정답이 틀렸습니다", "spam": "광고·도배", "other": "기타"}
STATUS_TEXT = {"pending": "공개 전", "open": "공개 중", "rejected": "반려", "closed": "닫힘", "deleted": "삭제됨"}
_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
_CT = {v: k for k, v in _EXT.items()}


def _rel(cid: str, name: str) -> str:
    return f"challenge_uploads/{cid}/{name}"


def _store(root: Path):
    return object_store.get_store(root)


# ── 검사 ──
def check_goal(goal: str) -> str:
    goal = " ".join((goal or "").split())
    if not 10 <= len(goal) <= 120:
        raise ChallengeError("과제는 10~120자로, 무엇을 찾으면 끝나는지 알 수 있게 적어 주세요.")
    if task_validator.needs_text_input(goal):
        raise ChallengeError("검색어를 입력해야 하는 과제는 저장 화면에서 할 수 없습니다. 누르기만으로 가는 과제로 적어 주세요.")
    if (v := task_validator.vague_target(goal)):
        raise ChallengeError(f"‘{v}’처럼 대상이 정해지지 않은 말 대신, 찾을 것을 구체적으로 적어 주세요.")
    return goal


def check_url(url: str) -> str:
    url = (url or "").strip()[:500]
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ChallengeError("사이트 주소는 http:// 또는 https://로 시작해야 합니다.")
    if not browser_safety.default_policy().check_url(url).allowed:
        raise ChallengeError("공개 인터넷 사이트 주소만 넣을 수 있습니다.")
    return url


def _box(raw, w: int, h: int, label: str) -> list:
    try:
        x, y, bw, bh = (float(v) for v in raw)
    except (TypeError, ValueError):
        raise ChallengeError(f"{label}: 네모가 표시되지 않았습니다.") from None
    x, y = max(0.0, x), max(0.0, y)
    bw, bh = min(bw, w - x), min(bh, h - y)
    if bw < MIN_BOX or bh < MIN_BOX:
        raise ChallengeError(f"{label}: 네모가 너무 작습니다(가로·세로 {MIN_BOX}px 이상).")
    return [round(x, 1), round(y, 1), round(bw, 1), round(bh, 1)]


def prepare_images(files: list) -> list:
    """[(bytes)] → [(data, mime, w, h)]. 형식·크기·장수 검사와 메타데이터 제거."""
    if not MIN_PAGES <= len(files) <= MAX_PAGES:
        raise ChallengeError(f"화면은 {MIN_PAGES}~{MAX_PAGES}장 올려 주세요.")
    out = []
    for i, data in enumerate(files, 1):
        if len(data) > MAX_IMAGE:
            raise ChallengeError(f"{i}번째 화면이 너무 큽니다({MAX_IMAGE // 1000}KB 이하).", 413)
        try:
            mime, w, h = image_ux.sniff(data)
            data = image_ux.strip_metadata(data, mime)
        except image_ux.ImageError as e:
            raise ChallengeError(f"{i}번째 화면: {e}") from None
        out.append((data, mime, w, h))
    return out


def check_meta(meta) -> dict:
    """브라우저가 보낸 표시 JSON의 형식만 본다(값은 아래 검사에서). 형식이 다르면 500이 아니라 안내로 끝낸다."""
    bad = ChallengeError("보낸 값이 올바르지 않습니다. 새로고침한 뒤 다시 시도해 주세요.")
    if not isinstance(meta, dict) or not isinstance(meta.get("pages"), list) or not all(isinstance(m, dict) for m in meta["pages"]):
        raise bad
    for k in ("url", "goal", "title", "blurb"):
        if meta.get(k) is not None and not isinstance(meta[k], str):
            raise bad
    for m in meta["pages"]:
        if m.get("note") is not None and not isinstance(m["note"], str):
            raise bad
    return meta


def _text(v, limit: int) -> str:
    """한 줄 글자: 제어 문자를 빼고 공백을 하나로. 화면에는 Jinja가 이스케이프해서 넣는다."""
    v = "".join(ch if ch.isprintable() else " " for ch in str(v or ""))
    return " ".join(v.split())[:limit]


def build_snapshot(meta: dict, images: list, names: list) -> dict:
    """올린 화면·표시한 네모 → 플레이 엔진이 읽는 스냅숏(challenge.snapshot_from_run과 같은 열쇠)."""
    meta = check_meta(meta)
    url, goal = check_url(meta.get("url")), check_goal(_text(meta.get("goal"), 200))
    marks = meta.get("pages") or []
    if len(marks) != len(images):
        raise ChallengeError("화면 수와 표시 수가 맞지 않습니다. 다시 시도해 주세요.")
    pages = []
    for i, ((_, _, w, h), name, mk) in enumerate(zip(images, names, marks)):
        last = i == len(images) - 1
        label = "도착 화면" if last else f"{i + 1}번째 화면"
        box = _box((mk or {}).get("box"), w, h, label)
        note = _text((mk or {}).get("note"), NOTE_MAX)
        page = {"step_no": i + 1, "shot": name, "url": "", "elements": [], "note": note, "dims": [w, h]}
        if last:
            page.update(go=None, answer_box=box)
        else:
            page["go"] = {"id": f"H-{i + 1}", "href": "", "text": note or f"{i + 1}번째로 누른 곳", "box": box}
        pages.append(page)
    moves = len(pages) - 1
    title = _text(meta.get("title"), challenge.TITLE_MAX)
    blurb = _text(meta.get("blurb"), challenge.BLURB_MAX)
    snap = {"origin": MODE, "goal": goal, "start_url": challenge.clean_url(url),
            "site_key": community_hub.site_key(urlparse(url).netloc),
            "success_criteria": [pages[-1]["note"] or "만든 사람이 표시한 도착 화면에 닿는다"],
            "judgement": None, "judge_version": None, "scoring_version": None, "screenshot_policy": None,
            "viewport": {"width": images[0][2], "height": images[0][3]}, "model": None, "path_run_id": None,
            "arrival": {"shot": names[-1], "box": pages[-1]["answer_box"], "met": [], "quotes": [pages[-1]["note"]] if pages[-1]["note"] else []},
            "pages": pages, "agent_path": [],
            "time_limit_s": challenge.LEVELS[1 if moves <= 2 else (2 if moves == 3 else 3)][2],
            "pii_confirmed": True}
    if title:
        snap["title"] = title
    if blurb:
        snap["blurb"] = blurb
    return snap


# ── 저장 ──
def _limits(conn, creator: str, cid: str | None) -> None:
    if cid is None:
        since = challenge._iso(challenge._now() - timedelta(days=1))
        made = conn.execute("SELECT COUNT(*) FROM challenges WHERE created_by = ? AND mode = ? AND created_at >= ?",
                            (creator, MODE, since)).fetchone()[0]
        if made >= DAILY_SUBMITS:
            raise ChallengeError(f"하루에 {DAILY_SUBMITS}개까지 만들 수 있습니다. 내일 다시 해 주세요.", 429)


def prepare_cover(data: bytes | None):
    """카드 썸네일(선택): 형식 검사와 이미지 정보 제거. 없으면 None(목록은 첫 화면을 쓴다)."""
    if not data:
        return None
    if len(data) > MAX_COVER:
        raise ChallengeError(f"썸네일이 너무 큽니다({MAX_COVER // 1000}KB 이하).", 413)
    try:
        mime, _w, _h = image_ux.sniff(data)
        return image_ux.strip_metadata(data, mime), mime
    except image_ux.ImageError as e:
        raise ChallengeError(f"썸네일: {e}") from None


def submit(root: Path, creator: str, meta: dict, files: list, cid: str | None = None, cover: bytes | None = None) -> str:
    """새로 만들거나(cid 없음) 공개 전·반려된 내 챌린지를 고친다. 결과는 바로 '공개 중'(D-093)."""
    if not creator:
        raise ChallengeError("로그인해야 만들 수 있습니다.", 401)
    meta = check_meta(meta)
    if meta.get("pii_confirmed") is not True:
        raise ChallengeError("개인정보가 보이는 화면이 없는지 확인하고 체크해 주세요.")
    old = None
    if cid:
        old = challenge.get(root, cid)
        if not old or old["mode"] != MODE or old["created_by"] != creator or old["status"] not in ("pending", "rejected"):
            raise ChallengeError("고칠 수 없는 챌린지입니다.", 404)
    images = prepare_images(files)
    cov = prepare_cover(cover)
    new_id = cid or challenge._id("ch_")
    names = [f"{i + 1:02d}.{_EXT[m]}" for i, (_, m, _, _) in enumerate(images)]
    snap = build_snapshot(meta, images, names)
    with challenge._db(root) as conn:
        _limits(conn, creator, cid)
    store = _store(root)
    for (data, mime, _, _), name in zip(images, names):
        store.put(neon_store.object_key(_rel(new_id, name)), data, mime)
    if old:  # 장수가 줄었으면 남는 옛 이미지를 지운다
        for name in old["snapshot"].get("images") or []:
            if name not in names:
                _delete_object(store, new_id, name)
    old_cover = old["snapshot"].get("cover") if old else None
    if cov:
        snap["cover"] = f"cover.{_EXT[cov[1]]}"
        store.put(neon_store.object_key(_rel(new_id, snap["cover"])), cov[0], cov[1])
    elif old_cover and meta.get("keep_cover") is True:
        snap["cover"] = old_cover
    if old_cover and old_cover != snap.get("cover"):
        _delete_object(store, new_id, old_cover)
    snap["images"] = names
    snap["review"] = {"status": "auto", "submitted_at": challenge._iso(challenge._now())}
    now = challenge._iso(challenge._now())
    with challenge._db(root) as conn:
        if old:
            conn.execute("UPDATE challenges SET goal = ?, site_key = ?, status = 'open', created_at = ? WHERE id = ?",
                         (snap["goal"], snap["site_key"], now, new_id))
            conn.execute("UPDATE mission_snapshots SET data = ?, created_at = ? WHERE challenge_id = ?",
                         (json.dumps(snap, ensure_ascii=False), now, new_id))
        else:
            conn.execute("INSERT INTO challenges VALUES (?, ?, 'user', '', '', '', ?, ?, 'open', ?, ?, NULL, NULL)",
                         (new_id, MODE, snap["site_key"], snap["goal"], creator, now))
            conn.execute("INSERT INTO mission_snapshots VALUES (?, ?, ?, ?)",
                         (new_id, challenge.SNAPSHOT_VERSION, json.dumps(snap, ensure_ascii=False), now))
        conn.commit()
    return new_id


def _delete_object(store, cid: str, name: str) -> None:
    try:
        store.delete(neon_store.object_key(_rel(cid, name)))
    except object_store.ObjectStoreError:
        pass  # 다음 삭제나 운영팀 정리에서 다시 지운다(목록에서는 이미 빠진다)


def load_cover(root: Path, ch: dict) -> tuple[bytes, str] | None:
    name = ch["snapshot"].get("cover")
    if not name:
        return None
    data = _store(root).get(neon_store.object_key(_rel(ch["id"], name)))
    return (data, _CT.get(name.rsplit(".", 1)[-1], "image/jpeg")) if data else None


def publish_pending(root: Path, creator: str) -> int:
    """D-093 전에 '승인 대기'로 남은 내 챌린지를 공개한다(만든 사람이 내 기록을 열 때). 공개한 수."""
    if not creator:
        return 0
    now = challenge._iso(challenge._now())
    with challenge._db(root) as conn:
        n = conn.execute("UPDATE challenges SET status = 'open', created_at = ? WHERE created_by = ? AND mode = ? AND status = 'pending'",
                         (now, creator, MODE)).rowcount
        conn.commit()
    return n or 0


def load_image(root: Path, ch: dict, page: int) -> tuple[bytes, str] | None:
    pages = ch["snapshot"]["pages"]
    if not 0 <= page < len(pages):
        return None
    name = pages[page]["shot"]
    data = _store(root).get(neon_store.object_key(_rel(ch["id"], name)))
    return (data, _CT.get(name.rsplit(".", 1)[-1], "image/jpeg")) if data else None


def purge_images(root: Path, ch: dict) -> None:
    """화면 이미지를 저장소에서 지운다(처리방침 4항: 닫거나 지우거나 숨기면 바로)."""
    store = _store(root)
    snap = ch["snapshot"]
    for name in (snap.get("images") or []) + ([snap["cover"]] if snap.get("cover") else []):
        _delete_object(store, ch["id"], name)


def delete(root: Path, ch: dict) -> None:
    """만든 사람이 지운다: 이미지와 신고 기록을 지우고, 챌린지는 '삭제됨'으로 남긴다(끝난 참여 기록은 보존 기간대로)."""
    purge_images(root, ch)
    now = challenge._iso(challenge._now())
    with challenge._db(root) as conn:
        conn.execute("DELETE FROM challenge_reports WHERE challenge_id = ?", (ch["id"],))
        conn.execute("UPDATE challenges SET status = 'deleted', closed_at = ?, close_reason = 'owner_deleted' WHERE id = ?", (now, ch["id"]))
        conn.execute("UPDATE challenge_attempts SET status = 'voided', void_reason = 'owner_deleted', ended_at = ? "
                     "WHERE challenge_id = ? AND status = 'active'", (now, ch["id"]))
        conn.commit()


# ── 운영팀 승인·신고 ──
def _set_review(conn, ch: dict, review: dict, status: str) -> None:
    snap = dict(ch["snapshot"])
    snap["review"] = {**(snap.get("review") or {}), **review}
    conn.execute("UPDATE challenges SET status = ? WHERE id = ?", (status, ch["id"]))
    conn.execute("UPDATE mission_snapshots SET data = ? WHERE challenge_id = ?", (json.dumps(snap, ensure_ascii=False), ch["id"]))


def review(root: Path, ch: dict, admin_id: str, approve: bool, reason: str = "") -> None:
    if ch["mode"] != MODE or ch["status"] != "pending":
        raise ChallengeError("승인 대기 중인 챌린지가 아닙니다.", 409)
    reason = " ".join((reason or "").split())[:REJECT_MAX]
    if not approve and not reason:
        raise ChallengeError("반려 이유를 적어 주세요. 만든 사람에게 보입니다.")
    now = challenge._iso(challenge._now())
    with challenge._db(root) as conn:
        _set_review(conn, ch, {"status": "approved" if approve else "rejected", "by": admin_id, "at": now, "reason": "" if approve else reason},
                    "open" if approve else "rejected")
        if approve:
            conn.execute("UPDATE challenges SET created_at = ? WHERE id = ?", (now, ch["id"]))  # 목록에는 공개한 때로 보인다
        conn.commit()


def report(root: Path, ch: dict, reporter: str, reason: str) -> bool:
    """한 사람이 같은 챌린지를 한 번만 신고한다. 새로 기록했으면 True."""
    if reason not in REPORT_REASONS:
        raise ChallengeError("신고 이유를 골라 주세요.")
    with challenge._db(root) as conn:
        n = conn.execute("INSERT INTO challenge_reports VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                         (ch["id"], reporter, reason, challenge._iso(challenge._now()))).rowcount
        conn.commit()
    return bool(n)


def hide(root: Path, ch: dict) -> None:
    challenge.close(root, ch["id"], "admin_hidden")
    purge_images(root, ch)


def admin_lists(root: Path) -> dict:
    """승인 대기(오래된 순)와 신고된 열린 챌린지(신고 많은 순)."""
    with challenge._db(root) as conn:
        pend = [r["id"] for r in conn.execute("SELECT id FROM challenges WHERE mode = ? AND status = 'pending' ORDER BY created_at",
                                              (MODE,)).fetchall()]
        rep = conn.execute("SELECT r.challenge_id, COUNT(*) AS n, MAX(r.created_at) AS last FROM challenge_reports r "
                           "JOIN challenges c ON c.id = r.challenge_id WHERE c.status = 'open' GROUP BY r.challenge_id ORDER BY n DESC").fetchall()
        reasons = {}
        for r in conn.execute("SELECT challenge_id, reason, COUNT(*) AS n FROM challenge_reports GROUP BY challenge_id, reason").fetchall():
            reasons.setdefault(r["challenge_id"], []).append(f"{REPORT_REASONS.get(r['reason'], r['reason'])} {r['n']}")
    pending = [c for c in (challenge.get(root, i) for i in pend) if c]
    reported = []
    for r in rep:
        c = challenge.get(root, r["challenge_id"])
        if c:
            reported.append({**c, "reports": r["n"], "report_reasons": reasons.get(c["id"], [])})
    return {"pending": pending, "reported": reported}


def can_view_raw(ch: dict, who: str | None, is_admin: bool) -> bool:
    """승인 전·반려 화면을 볼 수 있는 사람: 만든 사람(고치기)과 운영팀(검토)."""
    return ch["mode"] == MODE and ch["status"] != "deleted" and (is_admin or (bool(who) and ch["created_by"] == who))


def ai_try_link(root: Path, ch: dict, diagnosis_id: str) -> None:
    """'AI도 해 보기'로 만든 진단을 이 챌린지에 잇는다(결과는 소개 화면에서 그 진단의 판정으로 보인다)."""
    with challenge._db(root) as conn:
        snap = dict(ch["snapshot"])
        snap["ai_try"] = {"diagnosis_id": diagnosis_id, "at": challenge._iso(challenge._now())}
        conn.execute("UPDATE mission_snapshots SET data = ? WHERE challenge_id = ?", (json.dumps(snap, ensure_ascii=False), ch["id"]))
        conn.commit()
