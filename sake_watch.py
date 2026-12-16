#!/usr/bin/env python3
"""오사케다 · 사케무라 신상품/재입고 알림 (sake-watch v2, 상주형)

한 번 실행되면 RUN_MINUTES 동안 켜진 채로 직접 반복한다.
- 빠른 확인 (낮 1분 / 새벽 5분): 가게의 RESTOCK 코너 + 신상품 코너(최신순 앞부분)
    · RESTOCK 코너에 새로 들어온 상품 → 재입고 (가게 분류 그대로)
    · 처음 보는 상품 → 신상품
    · RESTOCK 코너에서 빠진 상품은 상품 페이지로 품절 여부 확인 → 품절이면 기록
- 전체 확인 (낮 10분 / 새벽 30분): 전체 상품 목록으로 빠진 변화 보완
- 알림: ntfy (재입고·신상품만). 품절은 history.csv 기록만.
- 저장: state.json(현재 상태), history.csv(사건 일지), status.json(실행 상태)
    · 30분마다, 그리고 종료 시 GitHub 저장소에 커밋

환경변수
  NTFY_TOPIC, KEYWORDS, NOTIFY_SOLDOUT_NEW, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  RUN_MINUTES (기본 330), ONCE=1 (한 번만 돌고 종료, 테스트용), NO_GIT=1 (커밋 안 함)
"""
import csv
import hashlib
import math
import re
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

SHOPS = {
    "osakeda.com": {"name": "오사케다", "restock": "재입고", "new": "전-상품-1", "vip": "v"},
    "sakemura.com": {"name": "사케무라", "restock": "재입고", "new": "전-상품", "vip": "vip"},
    # 사케도: 마츠리(한정판매) 코너에 올라오는 순간 알림. 공지방 기준 매일 9~16시 → 그 시간엔 15초마다
    "sakedoo.com": {"name": "사케도", "restock": "한정판매-세일", "new": None, "kind": "마츠리",
                    "window": (8, 55, 16, 10), "window_sec": 15},
}
STATE_FILE = os.environ.get("STATE_FILE", "state.json")
HISTORY_FILE = os.environ.get("HISTORY_FILE", "history.csv")
STATUS_FILE = os.environ.get("STATUS_FILE", "status.json")
UA = "Mozilla/5.0 (compatible; sake-watch personal restock notifier; low-frequency)"

RUN_MINUTES = float(os.environ.get("RUN_MINUTES", "330"))
FAST_DAY, FAST_NIGHT = 60, 300          # 빠른 확인 간격(초)
FAST_PEAK = 30                          # 입고가 몰리는 시간대 간격(초)
PEAK = [(8, 50, 12, 30), (16, 20, 19, 0)]  # 평일 KST (시작 시,분 ~ 끝 시,분)
FULL_DAY, FULL_NIGHT = 1800, 3600       # 전체 확인 간격(초) — 여러 쪽짜리라 가게 부담이 커서 드물게
COMMIT_EVERY = 1800                     # 저장소 커밋 간격(초)
NIGHT = (2, 8)                          # 새벽 시간대 (KST, 시)
NEW_LIMIT = 60                          # 신상품 코너에서 볼 최신 상품 수
MAX_PAGES = 40
MIN_RATIO = 0.7
MAX_INDIVIDUAL = 30
LIST_CHUNK = 15
SOLO_SCORE = 55      # 한꺼번에 많이 풀려도 이 점수 이상은 단건(바로 결제) 알림
SOLO_MAX = 15        # 그런 단건 알림 최대 개수
URGENT_SCORE = 75    # 이 점수 이상은 ntfy 최고 우선순위(5) + ⭐

# 정해진 입고 시각 (입고 기록 분석, 2026-12-13)
# - 오사케다: 매주 금요일 11:59~12:00에 P사케 30~40종이 한꺼번에 풀리고 대부분 0~2분 안에 품절
# - 사케무라: 월요일 오전(09:58~11:00 사이 무작위) 프리미엄 판매, 10~30종
# 이 시간에만 확인 간격을 확 줄이고(재입고 코너만), 몇 분 전에 미리 알림을 보낸다.
DROPS = [
    {"domain": "osakeda.com", "weekday": 4, "start": (11, 58), "end": (12, 5), "sec": 3,
     "pre": (11, 55), "msg": "5분 뒤 12:00 오사케다 금요일 입고 — 지난주 30~40종, 대부분 1~2분 안에 품절\n장바구니 비워 두기(한 주문 1병) · 인증번호는 네이버 메일로 → 메일 앱 열어 두기"},
    {"domain": "sakemura.com", "weekday": 0, "start": (9, 50), "end": (11, 30), "sec": 10,
     "pre": (9, 50), "msg": "사케무라 월요일 프리미엄 시간 (보통 10~11시 사이 무작위)\n결제 후 주문 완료 화면에서 「인증번호 받기」"},
]
NO_DROP_DAYS = [(12, 29), (12, 30), (12, 31), (1, 1), (1, 2), (1, 3), (1, 4)]   # 연말연시 휴무 예상
NEW_EVERY_IN_DROP = 15   # 집중 확인 중에도 신상품 코너는 15초마다만
CURRENCY_SYMBOL = {"JPY": "¥", "KRW": "₩", "USD": "$"}

# 가게별로 따로 쉬기: 제한(429/430)을 받으면 그 가게만 2분 → 4분 → … 최대 60분 쉬고, 성공하면 초기화
_backoff = {}       # domain -> 쉬는 끝 시각
_strikes = {}       # domain -> 연속 제한 횟수
_throttle_log = {}  # domain -> {코드: 횟수}


def shop_ready(domain):
    return time.time() >= _backoff.get(domain, 0)


def note_ok(domain):
    _strikes[domain] = 0


def note_throttle(domain, code, retry_after=None):
    n = _strikes.get(domain, 0) + 1
    _strikes[domain] = n
    wait = min(120 * 2 ** (n - 1), 3600)
    if retry_after:
        wait = max(wait, retry_after)
    if drop_now(domain):
        # 정해진 입고 시각에 2분씩 쉬면 놓치므로 짧게만 쉼 (그래도 계속 막히면 점점 늘림)
        wait = min(wait, 15 * n)
    _backoff[domain] = time.time() + wait
    log = _throttle_log.setdefault(domain, {})
    log[str(code)] = log.get(str(code), 0) + 1
    return wait


def now_kst():
    return datetime.now(KST)


def is_peak():
    n = now_kst()
    if n.weekday() >= 5:
        return False
    m = n.hour * 60 + n.minute
    return any(a * 60 + b <= m < c * 60 + d for a, b, c, d in PEAK)


def _in(n, a, b):
    m = n.hour * 60 + n.minute
    return a[0] * 60 + a[1] <= m < b[0] * 60 + b[1]


def drop_now(domain, n=None):
    """지금 정해진 입고 시각이면 그 설정"""
    n = n or now_kst()
    if (n.month, n.day) in NO_DROP_DAYS:
        return None
    for d in DROPS:
        if d["domain"] == domain and n.weekday() == d["weekday"] and _in(n, d["start"], d["end"]):
            return d
    return None


def drop_soon(minutes=8):
    """곧(또는 지금) 집중 확인 시간이면 True → 오래 걸리는 전체 확인을 미룬다"""
    n = now_kst()
    return any(drop_now(d["domain"], n + timedelta(minutes=k)) for d in DROPS for k in (0, minutes // 2, minutes))


def fast_interval(domain=None):
    d = drop_now(domain) if domain else None
    if d:
        return d["sec"]
    cfg = SHOPS.get(domain) or {}
    w = cfg.get("window")
    if w:
        n = now_kst()
        m = n.hour * 60 + n.minute
        if w[0] * 60 + w[1] <= m < w[2] * 60 + w[3]:
            return cfg["window_sec"]
    if is_night():
        return FAST_NIGHT
    return FAST_PEAK if is_peak() else FAST_DAY


def is_night():
    return NIGHT[0] <= now_kst().hour < NIGHT[1]


# ---------------------------------------------------------------- 네트워크
class Throttled(Exception):
    def __init__(self, url, code=429, retry_after=None):
        super().__init__(url)
        self.code = code
        self.retry_after = retry_after


RELAY_URL = os.environ.get("RELAY_URL", "").strip().rstrip("/")
RELAY_KEY = os.environ.get("RELAY_KEY", "").strip()
_relay_stats = {"ok": 0, "fail": 0, "direct": 0}


def _open(url):
    """Cloudflare 중계기가 있으면 그쪽으로, 중계기 자체가 고장이면 직접 요청"""
    if RELAY_URL and RELAY_KEY:
        req = urllib.request.Request(f"{RELAY_URL}/?u={urllib.parse.quote(url, safe='')}",
                                     headers={"x-key": RELAY_KEY, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                _relay_stats["ok"] += 1
                return r.read()
        except urllib.error.HTTPError as e:
            if e.headers and e.headers.get("x-upstream-status"):
                _relay_stats["ok"] += 1
                raise  # 가게가 보낸 응답(429 등) → 그대로 처리
            _relay_stats["fail"] += 1
        except Exception:
            _relay_stats["fail"] += 1
        _relay_stats["direct"] += 1
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def http_get(url, tries=3):
    for i in range(tries):
        try:
            return _open(url)
        except urllib.error.HTTPError as e:
            if e.code in (429, 430):
                # 가게가 "너무 많다"고 함 → 이번 확인은 포기, 그 가게만 쉬게 함
                ra = e.headers.get("Retry-After") if e.headers else None
                try:
                    ra = int(float(ra)) if ra else None
                except ValueError:
                    ra = None
                raise Throttled(url, e.code, ra)
            if e.code in (500, 502, 503, 504) and i < tries - 1:
                time.sleep(10 * (i + 1))
                continue
            raise
        except Exception:
            if i < tries - 1:
                time.sleep(5)
                continue
            raise


def get_json(url):
    return json.loads(http_get(url))


def parse_product(p):
    variants = p.get("variants") or []
    prices = []
    for v in variants:
        try:
            prices.append(float(v.get("price")))
        except (TypeError, ValueError):
            pass
    buy = next((v for v in variants if v.get("available")), variants[0] if variants else None)
    return {
        "title": (p.get("title") or "").strip(),
        "handle": p.get("handle") or "",
        "available": any(v.get("available") for v in variants),
        "price": min(prices) if prices else None,
        "variant": buy.get("id") if buy else None,
        "id": str(p.get("id") or ""),
    }


# 결제 직전 화면. 오사케다는 2026-12-15부터 결제 전에 관세청 일회용 인증번호(통관 확인)를 거쳐야 함 →
# 바로 결제창(/checkout)으로 가면 통관 인증을 건너뛰게 되므로 가게의 통관 인증 화면(/cart?view=customs)으로 보냄.
# 사케무라는 결제 뒤 주문 완료 화면에서 인증 → 결제창 직행 그대로.
BUY_RETURN = {"osakeda.com": "%2Fcart%3Fview%3Dcustoms"}
BUY_HINT = {"osakeda.com": "누르면 통관 인증 화면 → 네이버 메일 6자리 넣고 결제",
            "sakemura.com": "누르면 바로 결제 화면 · 결제 후 「인증번호 받기」 꼭"}


def buy_url(domain, it):
    """장바구니에 담고 결제 직전 화면으로 (장바구니의 다른 상품은 그대로 둠)"""
    if it.get("variant"):
        return f"https://{domain}/cart/add?id={it['variant']}&quantity=1&return_to={BUY_RETURN.get(domain, '/checkout')}"
    return product_url(domain, it)


def product_url(domain, it):
    return f"https://{domain}/products/{urllib.parse.quote(it['handle'])}"


def fetch_catalog(domain):
    """전체 상품 {id: item}"""
    items = {}
    for page in range(1, MAX_PAGES + 1):
        prods = get_json(f"https://{domain}/products.json?limit=250&page={page}").get("products", [])
        if not prods:
            break
        for p in prods:
            items[str(p["id"])] = parse_product(p)
        if len(prods) < 250:
            break
        if _between_pages:
            _between_pages(domain)
        time.sleep(3)
    return items


def fetch_collection(domain, handle, limit=250):
    h = urllib.parse.quote(handle)
    prods = get_json(f"https://{domain}/collections/{h}/products.json?limit={limit}").get("products", [])
    return {str(p["id"]): parse_product(p) for p in prods}


def fetch_available(domain, handle):
    d = get_json(f"https://{domain}/products/{urllib.parse.quote(handle)}.js")
    return bool(d.get("available"))


def fetch_currency(domain):
    try:
        return get_json(f"https://{domain}/cart.js").get("currency", "")
    except Exception:
        return ""


# ---------------------------------------------------------------- 알림
def notify(title, message, click=None, actions=None, priority=4):
    sent = False
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if topic:
        body = {"topic": topic, "title": title, "message": message, "tags": ["sake"], "priority": priority}
        if click:
            body["click"] = click
        if actions:
            body["actions"] = [{"action": "view", "label": a[0], "url": a[1], "clear": a[2] if len(a) > 2 else True}
                               for a in actions]
        req = urllib.request.Request("https://ntfy.sh/", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()
        sent = True
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        text = f"{title}\n{message}" + (f"\n{click}" if click else "")
        data = urllib.parse.urlencode({"chat_id": tg_chat, "text": text}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{tg_token}/sendMessage", data=data, timeout=20).read()
        sent = True
    if not sent:
        print("[알림 미설정]", title, "|", message.replace("\n", " / "))


def fmt_price(price, currency):
    if price is None:
        return ""
    sym = CURRENCY_SYMBOL.get(currency, "")
    num = f"{price:,.0f}" if float(price).is_integer() else f"{price:,.2f}"
    return f"{sym}{num}" if sym else f"{num} {currency}".strip()


def keyword_list():
    raw = os.environ.get("KEYWORDS", "")
    return [k.strip().lower() for k in raw.split(",") if k.strip()]


def matches(title, keywords):
    return not keywords or any(k in title.lower() for k in keywords)


_vip_cache = {}   # domain -> (가져온 시각, {상품id})


def vip_ids(domain, max_age=60):
    """가게의 VIP·VVIP 전용 코너에 올라온 상품 id. 실패하면 마지막으로 받은 목록."""
    cached = _vip_cache.get(domain)
    if cached and time.time() - cached[0] < max_age:
        return cached[1]
    handle = SHOPS[domain].get("vip")
    if not handle:
        return set()
    try:
        ids = set()
        for page in range(1, 9):
            h = urllib.parse.quote(handle)
            prods = get_json(f"https://{domain}/collections/{h}/products.json?limit=250&page={page}").get("products", [])
            ids.update(str(p["id"]) for p in prods)
            if len(prods) < 250:
                break
            time.sleep(1)
        _vip_cache[domain] = (time.time(), ids)
        return ids
    except Throttled:
        raise
    except Exception as e:
        print(f"  VIP 코너 목록 실패: {e}")
        return cached[1] if cached else set()


def is_vip(it, vip=frozenset()):
    """VIP·VVIP 등급 전용 상품: 전용 코너에 있거나, 상품명에 (VIP)/(VVIP), 주소 끝이 -vip/-vvip"""
    return bool((it.get("id") and it["id"] in vip)
                or re.search(r"\(\s*V?VIP\s*\)", it.get("title", ""), re.I)
                or re.search(r"-v?vip(-\d+)?$", it.get("handle", ""), re.I))


# ---------------------------------------------------------------- 평점 (사케 도감에서)
# 사케 도감 사이트(매일 갱신)에서 평점·리뷰 수를 회차 시작 때 한 번 받아 둔다.
# 알림 순간에는 받아 둔 목록에서 찾기만 하므로 알림이 늦어지지 않는다. 실패하면 평점 줄만 빠진다.
DOGAM_SITE = "https://zerocustom84-alt.github.io/sake-dogam/"
_dogam_fav = False   # 도감에 「알림 찜」(?fav=) 기능이 들어가 있으면 True → 알림에 「☆ 도감 찜」 버튼


# 철호님 즐겨찾기 칸의 고정 '찜 코드'. RELAY_KEY(비밀값)에서 한 방향으로 뽑아 저장소엔 안 드러난다.
# 알림 찜 링크마다 이 코드가 실려서, 어느 기기든 알림 찜을 한 번 누르면 철호님 칸에 붙고
# 기기 기록을 다 지워도 알림 찜 한 번이면 목록이 그대로 돌아온다(알림이 곧 열쇠).
DOGAM_USER = hashlib.sha256(("dogam-fav:" + os.environ.get("RELAY_KEY", "").strip()).encode()).hexdigest()[:24] \
    if os.environ.get("RELAY_KEY", "").strip() else ""


def dogam_fav_url(domain, it):
    """알림의 「☆ 도감 찜」: 누르면 도감이 열리며 그 술이 ★ 즐겨찾기에 담긴다 (도감에 기능이 있을 때만)"""
    p = {"sakemura.com": "s", "osakeda.com": "o", "sakedoo.com": "d"}.get(domain)
    if not (_dogam_fav and p and it.get("handle")):
        return None
    u = f"u={DOGAM_USER}&" if DOGAM_USER else ""
    return DOGAM_SITE + "?" + u + "fav=" + urllib.parse.quote(f"{p}:{it['handle']}", safe=":")


DOGAM_URL = os.environ.get("DOGAM_URL", "https://raw.githubusercontent.com/zerocustom84-alt/sake-dogam/main/index.html")
_ratings = {}


def load_ratings():
    global _ratings
    try:
        req = urllib.request.Request(DOGAM_URL, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            html = r.read().decode("utf-8")
        global _dogam_fav
        _dogam_fav = "/*fav-sync-v1*/" in html
        m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
        out = {}
        rows = json.loads(m.group(1))["rows"]
        try:
            global _brand_list, _scores
            _brand_list = sorted({r.get("b") for r in rows if r.get("b")}, key=len, reverse=True)
            sc = {}
            if _profile:
                for row in rows:
                    v = taste_score(row)
                    for dom, key in (("sakemura.com", "h"), ("osakeda.com", "oh"), ("sakedoo.com", "dh")):
                        if row.get(key):
                            sc.setdefault((dom, row[key]), v)
            _scores = sc
            print(f"취향 점수 {len(sc)}개 계산")
        except Exception as e:
            print(f"취향 점수 계산 실패 (알림은 그대로): {e}")
        for row in rows:
            rv = row.get("r") or []
            if len(rv) < 2 or not rv[0] or not rv[1]:
                continue
            val = (float(rv[0]), int(rv[1]))
            for dom, key in (("sakemura.com", "h"), ("osakeda.com", "oh"), ("sakedoo.com", "dh")):
                if row.get(key):
                    out.setdefault((dom, row[key]), val)
        if out:
            _ratings = out
        print(f"평점 목록 {len(out)}개 불러옴")
    except Exception as e:
        print(f"평점 목록을 못 불러옴 (알림은 평점 없이 그대로): {e}")


# ---------------------------------------------------------------- 취향 점수 (taste/taste_profile.json)
# 도감 술마다 0~100 점수를 회차 시작 때 미리 계산해 둔다. 알림 순간엔 찾기만 → 지연 없음.
# 도감에 아직 없는 새 술은 상품명 앞 브랜드로만 점수를 낸다. 무엇이 실패해도 점수 줄만 빠진다.
PROFILE_FILE = os.environ.get("PROFILE_FILE", "taste/taste_profile.json")
_profile = {}
_scores = {}        # (domain, handle) -> (점수, 이유)
_brand_list = []    # 긴 이름부터 (상품명 앞 브랜드 찾기용)


def load_profile():
    global _profile
    try:
        with open(PROFILE_FILE, encoding="utf-8") as f:
            _profile = json.load(f)
    except Exception as e:
        print(f"취향 프로필 없음 (점수 없이 그대로): {e}")
        _profile = {}


def taste_score(row, brand=None):
    """(점수 0~100, 이유) — 브랜드·인기·리뷰 수·맛 막대·스타일"""
    p = _profile
    if not p:
        return None
    w = p.get("weights", {})
    b = brand or row.get("b") or ""
    bw = p.get("brand_w", {}).get(b, 0.0)
    hw = p.get("hot_w", {}).get(b, 0.0)
    rv = row.get("r") or []
    n_rv = int(rv[1]) if len(rv) > 1 and rv[1] else 0
    rw = min(1.0, math.log1p(n_rv) / math.log1p(30))
    m = row.get("m") or []
    if len(m) == 3 and all(m):
        mm, sd = p.get("m_mean", [3, 3, 3]), p.get("m_sd", [1, 1, 1])
        z = sum(((m[k] - mm[k]) / sd[k]) ** 2 for k in range(3)) / 3
        tw = math.exp(-z / 2)
    else:
        tw = 0.5   # 맛 정보 없음 → 중간
    tags = p.get("tag_w", {})
    st = row.get("st") or []
    sw = max(0.0, min(1.0, sum(tags.get(s, 0) for s in st) / 2)) if st else 0.0
    score = (w.get("brand", 35) * bw + w.get("hot", 15) * hw + w.get("reviews", 10) * rw
             + w.get("taste", 25) * tw + w.get("style", 15) * sw)
    why = []
    nb = p.get("brand_buys", {}).get(b, 0)
    if b in p.get("p_brands", []):
        why.append(f"P사케 {b}")
    elif nb:
        why.append(f"{b} {nb}병 산 브랜드")
    if hw >= 0.6:
        why.append("금방 품절")
    if tw >= 0.75 and len(m) == 3 and all(m):
        why.append("맛 취향")
    return int(round(score)), " · ".join(why[:2])


def brand_from_title(title):
    t = title or ""
    while t.startswith("["):
        t2 = re.sub(r"^\[[^\]]*\]\s*", "", t)
        if t2 == t:
            break
        t = t2
    for b in _brand_list:
        if t.startswith(b):
            return b
    return ""


def score_of(domain, it):
    """알림용 (점수, 이유). 없으면 (None, '')"""
    try:
        v = _scores.get((domain, it.get("handle")))
        if v:
            return v
        if not _profile:
            return None, ""
        b = brand_from_title(it.get("title"))
        if not b:
            return None, ""
        return taste_score({"b": b}, b)   # 도감에 아직 없는 술: 브랜드로만
    except Exception:
        return None, ""


def taste_text(domain, it):
    sc, why = score_of(domain, it)
    if sc is None:
        return ""
    return f"취향 {sc}" + (f" · {why}" if why else "")


def rating_text(domain, it, short=False):
    try:
        v = _ratings.get((domain, it.get("handle")))
        if not v:
            return ""
        avg, n = v
        if short:
            return f"★{avg:.1f}({n})"
        return f"★{avg:.1f} · 리뷰 {n}" + ("" if domain == "sakemura.com" else " (사케무라 기준)")
    except Exception:
        return ""


def send_alerts(domain, name, events, currency, vip=frozenset()):
    """events: [(종류, item)] 중 신상품·재입고만 알림"""
    keywords = keyword_list()
    # VIP/VVIP 전용 상품은 등급 회원만 살 수 있어서 알림 제외 (기록은 남김). INCLUDE_VIP=1 이면 포함
    skip_vip = os.environ.get("INCLUDE_VIP", "0") != "1"
    ev = [(k, it) for k, it in events if k in ("신상품", "재입고", "마츠리") and matches(it["title"], keywords)
          and not (skip_vip and is_vip(it, vip))]
    if not ev:
        return
    # 취향 점수 높은 술부터 (금요일 12시처럼 40개가 한꺼번에 풀릴 때 좋은 술이 먼저 울리게)
    def _sc(x):
        s = score_of(domain, x[1])[0]
        return -(s if s is not None else -1)
    ev.sort(key=_sc)
    # 개수가 많아도 점수 높은 술은 '바로 결제' 단건 알림으로, 나머지만 묶음 알림으로
    if len(ev) > MAX_INDIVIDUAL:
        solo = [x for x in ev if (score_of(domain, x[1])[0] or 0) >= SOLO_SCORE][:SOLO_MAX]
        rest = [x for x in ev if x not in solo]
    else:
        solo, rest = ev, []
    for kind, it in solo:
        price = fmt_price(it["price"], currency)
        rt = rating_text(domain, it)
        tt = taste_text(domain, it)
        sc = score_of(domain, it)[0] or 0
        notify(f"[{name}] {kind}" + (" ⭐" if sc >= URGENT_SCORE else ""),
               it["title"] + (f"\n{price}" if price else "") + (f"\n{tt}" if tt else "") + (f"\n{rt}" if rt else "")
               + "\n" + BUY_HINT.get(domain, "누르면 바로 결제 화면"),
               click=buy_url(domain, it),
               actions=[("바로 결제", buy_url(domain, it)), ("상품 보기", product_url(domain, it))]
               + ([("☆ 도감 찜", dogam_fav_url(domain, it), False)] if dogam_fav_url(domain, it) else []),
               priority=5 if sc >= URGENT_SCORE else 4)
        time.sleep(0.3)
    if rest:
        n_new = sum(1 for k, _ in rest if k == "신상품")
        chunks = [rest[i:i + LIST_CHUNK] for i in range(0, len(rest), LIST_CHUNK)]
        for ci, chunk in enumerate(chunks, 1):
            lines = []
            for kind, it in chunk:
                price = fmt_price(it["price"], currency)
                rt = rating_text(domain, it, short=True)
                sc = score_of(domain, it)[0]
                lines.append(("🆕 " if kind == "신상품" else "🔁 ") + it["title"] + (f" ({price})" if price else "")
                             + (f" {rt}" if rt else "") + (f" 취향{sc}" if sc is not None else ""))
            notify(f"[{name}] " + ("그 밖의 " if solo else "") + f"신상품 {n_new} · 재입고 {len(rest) - n_new} ({ci}/{len(chunks)})",
                   "\n".join(lines), click=f"https://{domain}/collections/{urllib.parse.quote(SHOPS[domain]['restock'])}")
            time.sleep(1)


_between_pages = None   # 전체 확인 페이지 사이에 끼워 넣을 빠른 확인 (main 에서 설정)


# ---------------------------------------------------------------- 상태·기록
def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"shops": {}}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=0, sort_keys=True)


def append_history(rows):
    """rows: [(가게, 종류, 상품명, 가격)] — 키워드 필터와 무관하게 전부 기록"""
    if not rows:
        return
    stamp = now_kst().strftime("%Y-%m-%d %H:%M")
    new_file = not os.path.exists(HISTORY_FILE)
    with open(HISTORY_FILE, "a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["시각(KST)", "가게", "종류", "상품명", "가격"])
        for shop, kind, title, price in rows:
            w.writerow([stamp, shop, kind, title, price])


def record(domain, shop, events):
    """사건 기록 + 알림"""
    if not events:
        return
    cur = shop.get("currency", "")
    name = SHOPS[domain]["name"]
    vip = vip_ids(domain)
    tag = lambda k, it: k + "(VIP전용)" if is_vip(it, vip) else k
    append_history([(name, tag(k, it), it["title"], fmt_price(it["price"], cur)) for k, it in events])
    for k, it in events:
        print(f"  [{name}] {tag(k, it)}: {it['title']}")
    send_alerts(domain, name, events, cur, vip)


# ---------------------------------------------------------------- 확인 로직
def fast_check(domain, shop):
    """RESTOCK 코너 + 신상품 코너 확인"""
    cfg = SHOPS[domain]
    items = shop["items"]
    restock = fetch_collection(domain, cfg["restock"])
    newest = {}
    burst = drop_now(domain)
    if cfg.get("new") and (not burst or time.time() - shop.get("_last_new", 0) >= NEW_EVERY_IN_DROP):
        time.sleep(0.3 if burst else 1)
        newest = fetch_collection(domain, cfg["new"], NEW_LIMIT)
        shop["_last_new"] = time.time()
    kind = cfg.get("kind", "재입고")   # 코너에 새로 올라온 상품의 이름 (사케도는 "마츠리")
    prev_members = shop.get("restock_members")
    events = []

    if prev_members is None:
        # 처음: 현재 코너 구성을 기준으로만 저장
        shop["restock_members"] = sorted(restock)
        for pid, it in list(restock.items()) + list(newest.items()):
            items.setdefault(pid, it)
            items[pid].update(it)
        return events

    prev_set = set(prev_members)
    # 1) RESTOCK 코너에 새로 들어온 상품
    for pid, it in restock.items():
        old = items.get(pid)
        if pid not in prev_set and (old is None or not old.get("available")):
            # 코너에 올라왔는데 이미 다 팔렸으면 기록만 (1분 안에 품절된 한정 수량)
            events.append((kind if it["available"] else f"{kind}(즉시품절)", it))
        elif pid in prev_set and old is not None:
            # 코너에 계속 있는 상품의 재고 변화 (사케무라는 품절돼도 코너에 남겨 둠)
            if old.get("available") and not it["available"]:
                events.append(("품절", it))
            elif not old.get("available") and it["available"]:
                events.append(("재입고", it))
        items[pid] = {**(old or {}), **it}
    # 2) 신상품 코너의 처음 보는 상품 / 그 밖의 재고 변화
    for pid, it in newest.items():
        old = items.get(pid)
        if old is None:
            events.append(("신상품" if it["available"] else "신상품(품절)", it))
        elif not old.get("available") and it["available"]:
            events.append(("재입고", it))
        elif old.get("available") and not it["available"]:
            events.append(("품절", it))
        items[pid] = {**(old or {}), **it}
    # 3) RESTOCK 코너에서 빠진 상품 → 품절인지 확인
    for pid in prev_set - set(restock):
        old = items.get(pid)
        if not old or pid in newest:
            continue
        try:
            time.sleep(1)
            avail = fetch_available(domain, old["handle"])
        except Throttled:
            raise
        except Exception:
            continue
        if old.get("available") and not avail:
            events.append(("품절", old))
        old["available"] = avail
    shop["restock_members"] = sorted(restock)
    return events


def full_check(domain, shop):
    """전체 상품 목록으로 보완"""
    current = fetch_catalog(domain)
    prev = shop["items"]
    if len(prev) >= 20 and len(current) < len(prev) * MIN_RATIO:
        print(f"  [{SHOPS[domain]['name']}] 상품 수 급감({len(prev)}→{len(current)}), 일시 오류로 보고 건너뜀")
        return []
    restock_set = set(shop.get("restock_members") or [])
    events = []
    for pid, it in current.items():
        old = prev.get(pid)
        if old is None:
            if pid in restock_set:
                events.append((SHOPS[domain].get("kind", "재입고"), it))
            else:
                events.append(("신상품" if it["available"] else "신상품(품절)", it))
        elif not old.get("available") and it["available"]:
            events.append(("재입고", it))
        elif old.get("available") and not it["available"]:
            events.append(("품절", it))
    shop["items"] = current
    return events


# ---------------------------------------------------------------- 저장소 커밋 / 이어달리기
def git_commit(msg):
    if os.environ.get("NO_GIT") == "1":
        return
    files = [f for f in (STATE_FILE, HISTORY_FILE, STATUS_FILE) if os.path.exists(f)]
    try:
        subprocess.run(["git", "add", *files], check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            return
        subprocess.run(["git", "commit", "-q", "-m", msg], check=True)
        for _ in range(3):
            # 다른 회차의 커밋과 겹치면: history.csv 는 양쪽 줄을 합치고(.gitattributes union),
            # state/status 는 지금 회차 것을 우선. 그래도 실패하면 rebase 를 풀어 다음 기회에 재시도
            r = subprocess.run(["git", "pull", "-q", "--rebase", "-X", "theirs", "origin", "main"])
            if r.returncode != 0:
                subprocess.run(["git", "rebase", "--abort"])
                print("  저장소 동기화 실패 → 다음 저장 때 다시 시도")
                continue
            if subprocess.run(["git", "push", "-q"]).returncode == 0:
                return
            time.sleep(5)
        print("  커밋 push 실패")
    except Exception as e:
        print("  커밋 실패:", e)


def dispatch_next():
    """다음 회차 미리 실행 요청 (현재 회차가 끝나면 이어서 시작)"""
    if os.environ.get("NO_GIT") == "1" or not os.environ.get("GH_TOKEN"):
        return
    r = subprocess.run(["gh", "workflow", "run", "sake-watch.yml", "--ref", "main"], capture_output=True, text=True)
    print("  다음 회차 요청:", "성공" if r.returncode == 0 else r.stderr.strip())


# ---------------------------------------------------------------- 메인 루프
def main():
    state = load_state()
    start = time.time()
    deadline = start + RUN_MINUTES * 60
    once = os.environ.get("ONCE") == "1"
    status = {"run_started": now_kst().strftime("%Y-%m-%d %H:%M:%S"), "fast_checks": 0,
              "full_checks": 0, "errors": 0, "throttled": 0, "fast_times": []}
    load_profile()   # 취향 프로필 (없어도 감시는 그대로)
    load_ratings()   # 사케 도감 평점 + 취향 점수 (실패해도 감시는 그대로)
    status["ratings"] = len(_ratings)
    status["dogam_fav"] = _dogam_fav
    status["taste_scores"] = len(_scores)
    next_full = 0.0
    next_fast = {d: 0.0 for d in SHOPS}   # 가게마다 빠른 확인 시각 (사케도는 마츠리 시간에 더 자주)
    next_commit = start + COMMIT_EVERY
    dispatched = False
    first_run_report = []

    def run_fast(due):
        """빠른 확인 (RESTOCK·마츠리·신상품 코너)"""
        for domain in due:
            cfg = SHOPS[domain]
            next_fast[domain] = time.time() + fast_interval(domain)
            shop = state["shops"].get(domain)
            if not shop or not shop_ready(domain):
                continue
            try:
                record(domain, shop, fast_check(domain, shop))
                note_ok(domain)
            except Throttled as e:
                status["throttled"] += 1
                print(f"[{cfg['name']}] 가게가 요청을 제한함({e.code}) → {note_throttle(domain, e.code, e.retry_after) // 60}분 쉼")
            except Exception as e:
                status["errors"] += 1
                print(f"[{cfg['name']}] 빠른 확인 실패: {e}")
            time.sleep(1)
        stamp = now_kst().strftime("%H:%M:%S")
        status["fast_checks"] += 1
        status["last_fast"] = now_kst().strftime("%Y-%m-%d %H:%M:%S")
        status["fast_times"] = (status["fast_times"] + [stamp])[-30:]
        if len(due) == len(SHOPS) or status["fast_checks"] % 20 == 0:
            print(f"{stamp} 확인 완료 (빠른 {status['fast_checks']}회, 전체 {status['full_checks']}회)")

    def between_pages(current):
        """전체 확인(몇 분 걸림) 도중에도 마츠리 시간의 사케도는 제때 확인"""
        due = [d for d in SHOPS if d != current and time.time() >= next_fast[d]
               and ((SHOPS[d].get("window") and fast_interval(d) == SHOPS[d]["window_sec"]) or drop_now(d))]
        if due:
            run_fast(due)

    global _between_pages
    _between_pages = between_pages

    while True:
        t = time.time()
        if t >= deadline:
            break
        if not dispatched and not once and deadline - t < 600:
            dispatch_next()
            dispatched = True

        did = False
        # 0) 처음이면 전체 목록으로 기준 저장
        for domain, cfg in SHOPS.items():
            if state["shops"].get(domain, {}).get("items") or not shop_ready(domain):
                continue
            try:
                items = fetch_catalog(domain)
                state["shops"][domain] = {"items": items, "currency": fetch_currency(domain)}
                first_run_report.append(f"{cfg['name']} {len(items):,}개")
                print(f"[{cfg['name']}] 첫 실행: 상품 {len(items)}개 기준 저장")
                next_full = time.time() + (FULL_NIGHT if is_night() else FULL_DAY)
                did = True
                note_ok(domain)
            except Throttled as e:
                status["throttled"] += 1
                print(f"[{cfg['name']}] 가게가 요청을 제한함({e.code}) → {note_throttle(domain, e.code, e.retry_after) // 60}분 쉼")
            except Exception as e:
                status["errors"] += 1
                print(f"[{cfg['name']}] 첫 목록 실패: {e}")
        if first_run_report:
            notify("sake-watch 연결 완료 🍶", "기준 저장: " + ", ".join(first_run_report))
            first_run_report = []

        # 1) 빠른 확인 (RESTOCK·신상품 코너) — 가게 분류를 먼저 반영하려고 전체 확인보다 앞에
        # 확인 간격이 짧은 가게(마츠리 시간의 사케도)부터
        due = sorted((d for d in SHOPS if time.time() >= next_fast[d]), key=fast_interval)
        if due:
            run_fast(due)
            did = True

        # 1-1) 정해진 입고 시각 몇 분 전 미리 알림 (하루 한 번)
        try:
            n = now_kst()
            sent = state.setdefault("prealerts", {})
            for dcfg in DROPS:
                key = f"{dcfg['domain']}-{dcfg['weekday']}"
                start = n.replace(hour=dcfg["pre"][0], minute=dcfg["pre"][1], second=0, microsecond=0)
                if (n.weekday() == dcfg["weekday"] and (n.month, n.day) not in NO_DROP_DAYS
                        and start <= n < start + timedelta(minutes=10)
                        and sent.get(key) != n.strftime("%Y-%m-%d")):
                    sent[key] = n.strftime("%Y-%m-%d")
                    dom = dcfg["domain"]
                    notify(f"[{SHOPS[dom]['name']}] 곧 입고 ⏰", dcfg["msg"] + "\n지금 결제 화면 로그인 확인",
                           click=f"https://{dom}/collections/{urllib.parse.quote(SHOPS[dom]['restock'])}",
                           priority=5)
        except Exception as e:
            print("미리 알림 실패:", e)

        # 2) 전체 확인 (집중 확인 시간이 곧이면 미룸 — 몇 분 걸려서)
        if time.time() >= next_full and drop_soon():
            next_full = time.time() + 300
        if time.time() >= next_full:
            for domain, cfg in SHOPS.items():
                shop = state["shops"].get(domain)
                if not shop or not shop_ready(domain):
                    continue
                try:
                    if not shop.get("currency"):
                        shop["currency"] = fetch_currency(domain)
                    record(domain, shop, full_check(domain, shop))
                    note_ok(domain)
                except Throttled as e:
                    status["throttled"] += 1
                    print(f"[{cfg['name']}] 가게가 요청을 제한함({e.code}) → {note_throttle(domain, e.code, e.retry_after) // 60}분 쉼")
                except Exception as e:
                    status["errors"] += 1
                    print(f"[{cfg['name']}] 전체 확인 실패: {e}")
                between_pages(domain)
            status["full_checks"] += 1
            status["last_full"] = now_kst().strftime("%Y-%m-%d %H:%M:%S")
            next_full = time.time() + (FULL_NIGHT if is_night() else FULL_DAY)
            did = True
        if did:
            status["throttle_codes"] = _throttle_log
            status["relay"] = dict(_relay_stats, on=bool(RELAY_URL and RELAY_KEY))
            status["resting_until"] = {d: datetime.fromtimestamp(u, KST).strftime("%H:%M")
                                       for d, u in _backoff.items() if u > time.time()}
            save_state(state)
            with open(STATUS_FILE, "w", encoding="utf-8") as f:
                json.dump(status, f, ensure_ascii=False, indent=1)

        if once:
            break
        if time.time() >= next_commit:
            git_commit("update state")
            next_commit = time.time() + COMMIT_EVERY
        wake = [min(next_fast.values()), next_full, deadline] + [u for u in _backoff.values() if u > time.time()]
        time.sleep(max(1, min(min(wake), time.time() + 60) - time.time()))

    save_state(state)
    status["run_ended"] = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1)
    git_commit("update state (end of run)")


if __name__ == "__main__":
    sys.exit(main())
