"""Browser Safety: 외부 URL을 여는 모든 브라우저 실행에 공통으로 적용하는 안전 정책.

DETOUR AI는 사용자가 입력한 임의의 URL을 실제 브라우저로 연다. 따라서 안전은
프롬프트 지시가 아니라 코드에서 강제한다. 이 모듈은 세 겹으로 막는다.

1. URL 정책(check_url): http/https만, 허용 포트만, 호스트를 DNS로 해석한 모든 주소가
   공인(global) 주소여야 한다. 사설·loopback·link-local·multicast·예약·클라우드
   메타데이터 주소, IPv4-mapped IPv6를 거부한다.
2. 네트워크 가드(install_network_guard): 브라우저 컨텍스트의 모든 http(s) 요청
   (서브리소스 포함)을 가로채서
   - URL 정책을 다시 검사하고,
   - GET/HEAD가 아닌 요청(POST/PUT/PATCH/DELETE 등 외부 상태를 바꿀 수 있는 요청)을 차단하고,
   - 응답이 3xx면 리다이렉트 체인 전체를 한 홉씩 직접 따라가며 모든 목적지를 검사한다.
     (실험으로 확인: Playwright route는 브라우저가 따라가는 리다이렉트 홉을 다시
     가로채지 않는다. 그래서 체인을 먼저 검증한 뒤에만 브라우저에 넘긴다.)
3. Action Gateway(check_action): 클릭 대상이 로그인·결제·삭제·제출 등 외부 상태를
   바꿀 가능성이 있으면 실행 전에 막는다. GET 링크도 안전하다고 가정하지 않는다.
   이 판정은 키워드·폼 속성 기반 휴리스틱이며, 쓰기 요청 자체는 2번에서 막힌다.

남는 위험(알려진 한계, docs/SECURITY.md):
- DNS rebinding: 검사 시점과 브라우저가 실제로 연결하는 시점 사이에 DNS 응답이
  바뀌면 막지 못할 수 있다(검사 창을 줄였을 뿐 제거하지 못함).
- WebSocket/WebRTC 등 route로 가로채지 않는 채널.
- GET 요청으로 상태를 바꾸는 사이트(키워드에 걸리지 않는 경우).
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass, field
from typing import Callable, Iterable
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

DEFAULT_ALLOWED_PORTS = frozenset({80, 443})
SAFE_METHODS = frozenset({"GET", "HEAD"})

# 목록 조회용 POST(D-080): 상품·강좌 목록을 POST로 불러오는 사이트가 있다(운영 점검 2026-11-23: 29CM 70건·K-MOOC 7건이
# 막혀 목록이 비었다). 아래를 모두 만족하는 요청만 통과시킨다 — 페이지 이동·폼 제출·다른 사이트·쓰기처럼 보이는 주소는 계속 막는다.
#   화면 뒤 데이터 요청(xhr/fetch) · POST · 페이지 이동이 아님 · 지금 열린 페이지와 같은 사이트 · 주소에 쓰기/계정/결제 낱말이 없음 ·
#   GraphQL 변경(mutation)이 아님
READ_POST_RESOURCE_TYPES = frozenset({"xhr", "fetch"})
_WRITE_URL_RE = re.compile(
    r"(?<![a-z])(write|create|insert|update|modify|edit|save|submit|delete|remove|del|post|put|comment|reply|review|like|unlike|"
    r"follow|subscribe|unsubscribe|join|register|signup|sign-up|signin|sign-in|login|logout|log-in|auth|oauth|token|session|"
    r"password|passwd|account|member|cart|basket|order|checkout|pay|payment|purchase|coupon|point|wish|withdraw|transfer|"
    r"cancel|reserve|booking|apply|upload|send|vote|report)(?![a-z])",
    re.IGNORECASE,
)
_GRAPHQL_MUTATION_RE = re.compile(r'(^|["{\s])mutation[\s{(]', re.IGNORECASE)
# 국가 도메인의 2단계 이름(co.kr·go.kr 등): 같은 사이트 판단에서 마지막 세 부분을 본다
_SECOND_LEVEL_LABELS = frozenset({"co", "or", "go", "ac", "ne", "re", "pe", "ms", "hs", "es", "sc", "kg", "com", "net", "org", "gov", "edu"})


def site_of(host: str | None) -> str:
    """같은 사이트 판단용 이름: api.29cm.co.kr → 29cm.co.kr, docs.github.com → github.com. IP는 그대로."""
    h = (host or "").lower().rstrip(".")
    try:
        ipaddress.ip_address(h.strip("[]"))
        return h
    except ValueError:
        pass
    parts = h.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL_LABELS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def read_post_decision(method: str, resource_type: str, is_navigation: bool, url: str, page_url: str | None,
                       post_data: str | None) -> str | None:
    """목록 조회용 POST로 보고 통과시킬 수 있으면 None, 아니면 막는 이유."""
    if method.upper() != "POST":
        return "not_post"
    if is_navigation or resource_type not in READ_POST_RESOURCE_TYPES:
        return "not_data_request"
    if not page_url or site_of(urlparse(url).hostname) != site_of(urlparse(page_url).hostname):
        return "other_site"
    parsed = urlparse(url)
    if _WRITE_URL_RE.search(f"{parsed.path}?{parsed.query}"):
        return "write_like_url"
    if post_data and _GRAPHQL_MUTATION_RE.search(post_data[:2000]):
        return "graphql_mutation"
    return None
MAX_REDIRECT_HOPS = 5

# 이름으로 바로 거부하는 메타데이터 호스트(해석 결과와 무관하게 거부).
METADATA_HOSTNAMES = frozenset(
    {"metadata.google.internal", "metadata", "metadata.azure.com", "instance-data", "instance-data.ec2.internal"}
)
METADATA_IPS = frozenset(
    {ipaddress.ip_address("169.254.169.254"), ipaddress.ip_address("fd00:ec2::254"), ipaddress.ip_address("100.100.100.200")}
)

Resolver = Callable[[str], list]


class UnsafeUrlError(Exception):
    """정책상 열면 안 되는 URL."""


@dataclass(frozen=True)
class UrlDecision:
    allowed: bool
    reason: str
    host: str | None = None
    addresses: tuple = ()


def default_resolver(host: str) -> list:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({info[4][0] for info in infos})


def _ip_block_reason(ip: ipaddress._BaseAddress) -> str | None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        inner = _ip_block_reason(ip.ipv4_mapped)
        return f"ipv4_mapped:{inner}" if inner else None
    if ip in METADATA_IPS:
        return "cloud_metadata_address"
    if ip.is_unspecified:  # 0.0.0.0 은 is_private이기도 하므로 먼저 본다(사유를 정확히 남기기 위함)
        return "unspecified_address"
    if ip.is_loopback:
        return "loopback_address"
    if ip.is_link_local:
        return "link_local_address"
    if ip.is_private:
        return "private_address"
    if ip.is_multicast:
        return "multicast_address"
    if ip.is_unspecified:
        return "unspecified_address"
    if ip.is_reserved:
        return "reserved_address"
    if not ip.is_global:
        return "non_global_address"
    return None


@dataclass
class NetworkPolicy:
    """실행 하나에 적용할 네트워크 정책.

    기본값은 운영용(엄격)이다. 로컬 fixture 테스트는 for_local_testing()으로
    loopback 호스트를 명시적으로 허용한다 — 기본 정책을 느슨하게 만들지 않는다.
    """

    allowed_ports: frozenset = DEFAULT_ALLOWED_PORTS
    allow_hosts: frozenset = frozenset()          # 해석 결과 검사를 건너뛸 호스트(테스트 전용)
    block_non_get: bool = True
    allow_read_post: bool = True                  # 같은 사이트의 목록 조회용 POST는 통과(D-080). False면 예전처럼 전부 막음
    resolver: Resolver = default_resolver
    _cache: dict = field(default_factory=dict, repr=False)

    @classmethod
    def for_local_testing(cls, hosts: Iterable[str] = ("127.0.0.1", "localhost")) -> "NetworkPolicy":
        return cls(allowed_ports=frozenset(), allow_hosts=frozenset(hosts))

    def check_url(self, url: str) -> UrlDecision:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return UrlDecision(False, f"scheme_not_allowed:{parsed.scheme or 'none'}")
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host:
            return UrlDecision(False, "missing_host")
        if parsed.username or parsed.password:
            return UrlDecision(False, "credentials_in_url", host)

        if host in self.allow_hosts:
            return UrlDecision(True, "allow_listed_host", host)

        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError:
            return UrlDecision(False, "invalid_port", host)
        if self.allowed_ports and port not in self.allowed_ports:
            return UrlDecision(False, f"port_not_allowed:{port}", host)

        if host in METADATA_HOSTNAMES or host.endswith(".internal") or host.endswith(".local") or host == "localhost":
            return UrlDecision(False, "internal_hostname", host)

        try:
            literal = ipaddress.ip_address(host.strip("[]"))
            addresses = [str(literal)]
        except ValueError:
            if host in self._cache:
                addresses = self._cache[host]
            else:
                try:
                    addresses = list(self.resolver(host))
                except (OSError, UnicodeError) as e:
                    return UrlDecision(False, f"dns_resolution_failed:{type(e).__name__}", host)
                self._cache[host] = addresses
        if not addresses:
            return UrlDecision(False, "dns_no_address", host)

        for addr in addresses:
            reason = _ip_block_reason(ipaddress.ip_address(addr.split("%")[0]))
            if reason:
                return UrlDecision(False, reason, host, tuple(addresses))
        return UrlDecision(True, "public_address", host, tuple(addresses))

    def require(self, url: str) -> UrlDecision:
        decision = self.check_url(url)
        if not decision.allowed:
            raise UnsafeUrlError(f"정책상 열 수 없는 URL입니다({decision.reason}): {redact_url(url)}")
        return decision


# ---------------------------------------------------------------------------
# 네트워크 가드 (브라우저 컨텍스트 전체에 적용)
# ---------------------------------------------------------------------------


@dataclass
class GuardLog:
    blocked: list = field(default_factory=list)   # 정책 차단: [{url, method, reason, resource_type}]
    fetch_failures: list = field(default_factory=list)  # 정책과 무관한 네트워크/페이지 종료 실패
    allowed_count: int = 0
    read_posts: list = field(default_factory=list)  # 통과시킨 목록 조회용 POST: [{url}] (D-080)

    def summary(self) -> dict:
        reasons: dict = {}
        for b in self.blocked:
            reasons[b["reason"]] = reasons.get(b["reason"], 0) + 1
        return {
            "allowed_requests": self.allowed_count,
            "blocked_requests": len(self.blocked),
            "blocked_by_reason": reasons,
            "fetch_failures": len(self.fetch_failures),
            "read_posts_allowed": len(self.read_posts),
        }


def _is_redirect(status: int) -> bool:
    return status in (301, 302, 303, 307, 308)


def install_network_guard(context, policy: NetworkPolicy, log: GuardLog | None = None) -> GuardLog:
    """context의 모든 요청에 정책을 건다. 반환된 GuardLog에 차단 내역이 쌓인다."""
    log = log or GuardLog()

    def _block(route, request, reason: str) -> None:
        log.blocked.append(
            {"url": redact_url(request.url), "method": request.method, "reason": reason, "resource_type": request.resource_type}
        )
        try:
            route.abort("blockedbyclient")
        except Exception:  # noqa: BLE001 - 이미 닫힌 페이지 등
            pass

    def _handler(route, request) -> None:
        url = request.url
        scheme = urlparse(url).scheme
        if scheme in ("data", "blob", "about"):
            route.continue_()
            return
        if policy.block_non_get and request.method.upper() not in SAFE_METHODS:
            why = _read_post_block_reason(request) if policy.allow_read_post else "disabled"
            if why is not None:
                _block(route, request, f"write_method_blocked:{request.method.upper()}")
                return
            log.read_posts.append({"url": redact_url(url)})
        decision = policy.check_url(url)
        if not decision.allowed:
            _block(route, request, decision.reason)
            return
        try:
            response = route.fetch(max_redirects=0)
        except Exception as e:  # noqa: BLE001 - 정책 차단이 아니라 네트워크/종료 실패로 따로 기록
            log.fetch_failures.append({"url": redact_url(url), "error": type(e).__name__, "resource_type": request.resource_type})
            try:
                route.abort("failed")
            except Exception:  # noqa: BLE001
                pass
            return
        if _is_redirect(response.status):
            hop_url, current = url, response
            for _ in range(MAX_REDIRECT_HOPS):
                location = current.headers.get("location")
                if not location:
                    break
                hop_url = urljoin(hop_url, location)
                hop_decision = policy.check_url(hop_url)
                if not hop_decision.allowed:
                    _block(route, request, f"redirect_to_blocked_target:{hop_decision.reason}")
                    return
                try:
                    current = context.request.fetch(hop_url, method="GET", max_redirects=0)
                except Exception:  # noqa: BLE001
                    break
                if not _is_redirect(current.status):
                    break
            else:
                _block(route, request, "too_many_redirects")
                return
        log.allowed_count += 1
        try:
            route.fulfill(response=response)
        except Exception:  # noqa: BLE001
            pass

    context.route("**/*", _handler)
    return log


def _read_post_block_reason(request) -> str | None:
    """Playwright 요청으로 read_post_decision을 부른다. 지금 열린 페이지(최상위) 주소를 못 읽으면 막는다."""
    try:
        page_url = request.frame.page.url
    except Exception:  # noqa: BLE001 - 서비스 워커 등 프레임이 없는 요청
        page_url = None
    try:
        post_data = request.post_data
    except Exception:  # noqa: BLE001 - 글자로 읽을 수 없는 본문
        post_data = None
    return read_post_decision(request.method, request.resource_type, request.is_navigation_request(), request.url,
                              page_url, post_data)


def check_final_url(page, policy: NetworkPolicy) -> UrlDecision:
    """내비게이션이 끝난 뒤 최종 URL을 다시 검사하는 안전망."""
    url = page.url
    if urlparse(url).scheme in ("about", "data", "chrome-error"):
        return UrlDecision(True, "non_network_page")
    return policy.check_url(url)


# ---------------------------------------------------------------------------
# Action Gateway (클릭 전 위험 행동 차단)
# ---------------------------------------------------------------------------

# 외부 상태를 바꾸거나 계정·결제·개인정보로 이어질 가능성이 큰 행동. 대소문자 무시, 부분 일치.
# 계정(로그인·가입·계정 찾기·본인 확인). 클릭 차단과 도착 화면의 로그인 화면 판별(outcome_judge)이 같은 목록을 쓴다.
ACCOUNT_LABEL_PATTERNS = [
    # 영어는 앞 글자 경계를 둔다: 'Designing'의 sign in, 'catalogin…'의 login을 계정 행동으로 보지 않는다
    r"로그인", r"로그아웃", r"회원\s*가입", r"회원\s*탈퇴", r"탈퇴", r"(?<![a-z])sign\s*(in|up|out)",
    r"(?<![a-z])log\s*(in|out)", r"(?<![a-z])register", r"create\s+(an\s+)?account",
    r"비밀번호\s*(찾기|재설정|변경|초기화|분실)", r"비번\s*찾기", r"아이디\s*(찾기|분실)", r"id\s*/\s*(pw|비밀번호)\s*찾기",
    r"계정\s*(찾기|복구|만들기|생성|잠금\s*해제)", r"본인\s*(인증|확인)", r"휴대\s*(폰|전화)\s*인증", r"아이핀\s*인증",
    r"(공동|공인|금융)\s*인증서", r"간편\s*(로그인|인증)", r"인증\s*번호", r"2\s*(단계|차)\s*인증", r"회원\s*정보\s*(수정|변경)",
    r"forgot\s+(your\s+)?(password|username|user\s*id|id)", r"reset\s+(your\s+)?password", r"change\s+password",
    r"recover\s+(your\s+)?account", r"account\s+recovery", r"verify\s+(your\s+)?identity",
    r"two[\s-]*(factor|step)", r"\b2fa\b", r"\botp\b", r"one[\s-]*time\s+(password|code)", r"\bsso\b", r"single\s+sign[\s-]*on",
]
ACCOUNT_HREF_PATTERNS = [
    # 앞 글자 경계: designing·catalogindex 같은 단어 속 sign-in·login은 계정 경로가 아니다
    r"(?<![a-z])log-?in", r"(?<![a-z])sign-?(in|up)", r"/o?auth2?/", r"/sso\b", r"/register", r"/join\b",
    r"find[_-]?(id|pw|pass)", r"forgot", r"reset[_-]?pass", r"/password", r"/account/(recover|login)",
]
ACCOUNT_LABEL_RE = re.compile("|".join(ACCOUNT_LABEL_PATTERNS), re.IGNORECASE)
ACCOUNT_HREF_RE = re.compile("|".join(ACCOUNT_HREF_PATTERNS), re.IGNORECASE)

RISKY_LABEL_PATTERNS = [
    *ACCOUNT_LABEL_PATTERNS,
    # 결제·주문
    r"결제", r"구매", r"주문", r"장바구니\s*담기", r"바로\s*구매", r"checkout", r"buy\s+now", r"purchase",
    r"place\s+order", r"add\s+to\s+(cart|bag|basket)", r"pay\b", r"payment",
    # 삭제·변경
    r"삭제", r"제거", r"취소하기", r"delete", r"remove", r"unsubscribe", r"구독\s*취소",
    # 제출·전송·등록
    r"제출", r"전송", r"보내기", r"등록하기", r"작성\s*완료", r"신청하기", r"예약하기", r"submit", r"send\b",
    r"post\s+comment", r"upload", r"업로드", r"book\s+now", r"reserve",
]
RISKY_HREF_PATTERNS = [
    *ACCOUNT_HREF_PATTERNS,
    r"logout", r"log-out", r"signout", r"sign-out", r"/delete", r"[?&](action|cmd)=(delete|remove|logout)",
    r"unsubscribe", r"/cart/add", r"add-to-cart", r"/checkout", r"/payment", r"/order",
]
_RISKY_LABEL_RE = re.compile("|".join(RISKY_LABEL_PATTERNS), re.IGNORECASE)
_RISKY_HREF_RE = re.compile("|".join(RISKY_HREF_PATTERNS), re.IGNORECASE)


@dataclass(frozen=True)
class ActionDecision:
    allowed: bool
    reason: str


# 사이트가 자동화·비정상 접속을 막는 화면(D-064). 이런 화면의 보안 절차(캡차·'제한 해제')는 시도하지 않고 멈춘다.
# 실사용 근거: 운영 네이버 진단(2026-11-17) 'AI 검색' 클릭 뒤 "검색 서비스 이용이 제한되었습니다" 화면에서 에이전트가 '제한 해제'를 눌렀다.
# 오탐을 줄이려고 (1) 강한 문구는 제목·본문 앞부분, (2) 약한 문구(captcha·access denied 등)는 제목에서만 보고,
# (3) 누를 수 있는 요소가 적은(차단 화면은 보통 단순하다) 화면에서만 차단으로 본다.
_AUTOMATION_BLOCK_STRONG_RE = re.compile(
    r"검색\s*서비스\s*이용이\s*제한|비정상적인\s*(검색|접근|트래픽|움직임|요청)|자동\s*입력\s*방지|보안\s*절차를\s*통과|"
    r"로봇이\s*아닙니다|unusual traffic|are you a robot|verify (that )?you are (a )?human|checking your browser|"
    r"attention required|"
    # 2026-11-23 정부24: 자동 브라우저에 '서비스 접속이 차단되었습니다 / 현재 접속하신 단말에서는 접속이 불가능합니다'(요소 0개)
    r"(서비스\s*)?(접속|접근)이\s*(차단|제한)되었습니다|접속하신\s*단말에서는\s*접속이\s*불가능", re.I)
_AUTOMATION_BLOCK_TITLE_RE = re.compile(r"captcha|access denied|request blocked|just a moment", re.I)
AUTOMATION_BLOCK_MAX_ELEMENTS = 15


def detect_automation_block(title: str | None, text_head: str | None, element_count: int) -> str | None:
    """자동화 차단 화면이면 걸린 문구, 아니면 None. element_count는 관찰한 누를 수 있는 요소 수."""
    if element_count > AUTOMATION_BLOCK_MAX_ELEMENTS:
        return None
    m = _AUTOMATION_BLOCK_STRONG_RE.search(f"{title or ''}\n{(text_head or '')[:1500]}") or \
        _AUTOMATION_BLOCK_TITLE_RE.search(title or "")
    return m.group(0) if m else None


# 링크 카드(제목 + 긴 설명문)는 앞쪽 제목 부분만 위험 낱말을 본다(D-080). 운영 점검(2026-11-23) Supabase 'Auth' 문서 카드의
# 설명문 "...OAuth, and mobile logins..."의 logins 때문에 문서 링크를 로그인으로 막았다. 주소 검사는 그대로 전부 본다.
LONG_LABEL_CHARS = 60
LABEL_HEAD_CHARS = 40


def _label_head(label: str, href: str | None) -> str:
    if href and len(label) > LONG_LABEL_CHARS:
        return label[:LABEL_HEAD_CHARS]
    return label


def check_action(action: str, element: dict | None) -> ActionDecision:
    """Executor의 행동을 실행 전에 검사한다. element는 Executor 관찰의 요소 dict이며
    선택적으로 form_method(get/post/None), is_submit(bool)를 포함할 수 있다."""
    if action not in ("click", "hover"):
        return ActionDecision(True, "non_element_action")
    if element is None:
        return ActionDecision(False, "unknown_target")

    label = " ".join(filter(None, [element.get("text"), element.get("aria_label"), element.get("name_hint")]))  # D-106: 이미지 alt·title도
    if label and _RISKY_LABEL_RE.search(_label_head(label, element.get("href"))):
        if action == "hover":
            return ActionDecision(True, "hover_on_risky_label_allowed")
        return ActionDecision(False, "risky_label")

    href = element.get("href") or ""
    if href:
        parsed = urlparse(href)
        if parsed.scheme in ("mailto", "tel", "sms", "intent", "file", "ftp"):
            return ActionDecision(False, f"external_scheme:{parsed.scheme}")
        if _RISKY_HREF_RE.search(href):
            return ActionDecision(False, "risky_href")

    if element.get("is_submit"):
        method = (element.get("form_method") or "get").lower()
        if method != "get":
            return ActionDecision(False, f"form_submit_{method}")
    return ActionDecision(True, "no_risk_signal")


# ---------------------------------------------------------------------------
# 로그·프롬프트용 비밀정보 가리기
# ---------------------------------------------------------------------------

_SENSITIVE_QUERY_KEYS = re.compile(
    r"(token|key|secret|session|sid|auth|password|passwd|pwd|code|signature|sig|credential|jwt)", re.IGNORECASE
)


def redact_url(url: str) -> str:
    """쿼리스트링의 비밀처럼 보이는 값과 URL 안 계정정보를 가린다."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    if not parsed.scheme:
        return url
    netloc = parsed.hostname or ""
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    query = urlencode(
        [(k, "[REDACTED]" if _SENSITIVE_QUERY_KEYS.search(k) else v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)]
    )
    return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, query, parsed.fragment))


def default_policy() -> NetworkPolicy:
    """운영 기본 정책. 실행마다 새 객체(=DNS 캐시도 실행 단위로 격리)."""
    return NetworkPolicy()
