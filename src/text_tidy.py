"""화면에 보여 줄 요소 이름·페이지 제목 다듬기(D-109). 저장된 원본은 바꾸지 않고 보여 줄 때만 쓴다."""
from __future__ import annotations

import re

_CODE_RE = re.compile(r"[\w.\-]+=[^\s,]*(?:,[\w.\-]+=[^\s,]*)*")   # fnctId=sitemenu,menuViewType=top 같은 코드 조각
_HANGUL_LATIN_RE = re.compile(r"([가-힣])([A-Z])")                   # 더보기READ MORE → 더보기 READ MORE
_LATIN_HANGUL_RE = re.compile(r"([A-Z]{2,})([가-힣])")               # MORE더보기 → MORE 더보기
_TITLE_EDGE_RE = re.compile(r"^[\s\-|·:–—_/]+|[\s\-|·:–—_/]+$")


def label(text) -> str:
    """요소 이름: 붙은 한글·영문 사이를 띄우고 코드 조각을 지운다."""
    s = _CODE_RE.sub(" ", str(text or ""))
    s = _HANGUL_LATIN_RE.sub(r"\1 \2", s)
    s = _LATIN_HANGUL_RE.sub(r"\1 \2", s)
    s = " ".join(s.split())
    return s.rstrip("…").strip() if s.strip("… ") else ""


def title(text) -> str:
    """페이지 제목: 앞뒤의 구분 기호(‘동양공지 -’의 ‘-’ 등)를 지운다."""
    return _TITLE_EDGE_RE.sub("", " ".join(str(text or "").split()))


def dedupe_words(text: str) -> str:
    """앞말이 바로 뒷말에 들어 있으면 하나로: ‘DMU 공지 공지사항 더보기’ → ‘DMU 공지사항 더보기’."""
    words = str(text or "").split()
    out = [w for i, w in enumerate(words) if not (i + 1 < len(words) and len(w) >= 2 and words[i + 1].startswith(w))]
    return " ".join(out)
