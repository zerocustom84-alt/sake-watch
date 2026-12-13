#!/usr/bin/env python3
"""철호님 취향 프로필 만들기 → taste/taste_profile.json

입력
  --purchases  구매 목록 JSON (입고 현황 DB에서 뽑은 [가게, 도감 술 이름, 가격, 다마심(1/0), 주문일])
  --notes      마시고 남긴 한 줄 메모 정리본 JSON (선택) [{"t": 술 이름, "like": -2~2, "tags": [...]}]
  --dogam      사케 도감 index.html (기본: ../sake-dogam/index.html)
  history.csv  이 저장소의 입고 기록 (브랜드별 품절 속도)
출력에는 구매 목록 자체는 넣지 않고, 브랜드 가중치·맛 취향·스타일 가중치만 넣는다 (공개 저장소라서).
"""
import argparse, collections, csv, json, math, re, statistics
from datetime import datetime

P_BRANDS = ["지콘", "쥬욘다이", "아라마사", "하나아비", "소가페루에피스", "신슈키레이", "우부스나"]


def load_dogam(path):
    h = open(path, encoding="utf-8").read()
    return json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', h, re.S).group(1))["rows"]


def brand_of(title, brands):
    t = title
    while t.startswith("["):
        t = re.sub(r"^\[[^\]]*\]\s*", "", t)
    for b in brands:
        if t.startswith(b):
            return b
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--purchases", required=True)
    ap.add_argument("--notes")
    ap.add_argument("--dogam", default="../sake-dogam/index.html")
    ap.add_argument("--history", default="history.csv")
    ap.add_argument("--out", default="taste/taste_profile.json")
    a = ap.parse_args()

    rows = load_dogam(a.dogam)
    byt = {}
    for r in rows:
        byt.setdefault(r["t"], r)
    brands = sorted({r["b"] for r in rows if r.get("b")}, key=len, reverse=True)

    # 1) 구매 → 브랜드·맛·스타일
    buys = [p for p in json.load(open(a.purchases, encoding="utf-8")) if p[1] in byt]
    bc = collections.Counter(byt[p[1]]["b"] for p in buys)
    fin = collections.Counter(byt[p[1]]["b"] for p in buys if p[3])
    ms = [byt[p[1]]["m"] for p in buys if all(byt[p[1]].get("m") or [0])]
    ms = [m for m in ms if len(m) == 3 and all(m)]
    m_mean = [round(statistics.mean(x[k] for x in ms), 2) for k in range(3)]
    m_sd = [round(max(0.7, statistics.pstdev(x[k] for x in ms)), 2) for k in range(3)]

    base = collections.Counter(s for r in rows for s in r.get("st", []))
    mine = collections.Counter(s for p in buys for s in byt[p[1]].get("st", []))
    n_all, n_me = len(rows), len(buys)
    tag_w = {}
    for s, c in mine.items():
        lift = (c / n_me) / (base[s] / n_all)
        if c >= 3 and lift > 1.2:
            tag_w[s] = round(min(1.0, math.log(lift) / math.log(4)), 2)

    brand_w = {}
    for b, c in bc.items():
        brand_w[b] = round(min(1.0, 0.35 + 0.09 * c + 0.04 * fin[b]), 2)
    for b in P_BRANDS:
        brand_w[b] = max(brand_w.get(b, 0), 1.0)

    # 2) 메모(마셔 보고 남긴 말) → 브랜드·스타일 보정
    notes = json.load(open(a.notes, encoding="utf-8")) if a.notes else []
    for n in notes:
        r = byt.get(n.get("t")) or {}
        b = r.get("b") or brand_of(n.get("t", ""), brands)
        like = max(-2, min(2, int(n.get("like", 0))))
        if b:
            brand_w[b] = round(max(0.0, min(1.0, brand_w.get(b, 0.4) + 0.15 * like)), 2)
        for s in n.get("tags", []):
            tag_w[s] = round(max(-1.0, min(1.0, tag_w.get(s, 0) + 0.1 * like)), 2)

    # 3) 입고 기록 → 브랜드별 '금방 품절' 정도 (유명·인기 지표)
    hist = list(csv.reader(open(a.history, encoding="utf-8-sig")))[1:]
    ev = collections.defaultdict(list)
    for ts, shop, kind, title, _ in hist:
        if "VIP" in kind:
            continue
        ev[(shop, title)].append((ts, kind.split("(")[0], "즉시품절" in kind))
    stat = collections.defaultdict(lambda: [0, 0])
    for (shop, title), L in ev.items():
        L.sort()
        b = brand_of(title, brands)
        if not b:
            continue
        for i, (ts, k, inst) in enumerate(L):
            if k not in ("재입고", "신상품", "마츠리"):
                continue
            stat[b][0] += 1
            if inst:
                stat[b][1] += 1
                continue
            for ts2, k2, _ in L[i + 1:]:
                if k2 == "품절":
                    m = (datetime.strptime(ts2, "%Y-%m-%d %H:%M") - datetime.strptime(ts, "%Y-%m-%d %H:%M")).total_seconds() / 60
                    if m <= 5:
                        stat[b][1] += 1
                    break
                if k2 in ("재입고", "신상품", "마츠리"):
                    break
    hot_w = {b: round((f / n) * min(1.0, n / 5), 2) for b, (n, f) in stat.items() if n >= 3 and f}

    prof = {
        "_설명": "sake-watch 알림의 '취향 점수'에 쓰는 철호님 취향 프로필. taste/build_profile.py 로 다시 만든다.",
        "made": datetime.now().strftime("%Y-%m-%d"),
        "n_purchases": n_me,
        "n_notes": len(notes),
        "weights": {"brand": 35, "hot": 15, "reviews": 10, "taste": 25, "style": 15},
        "p_brands": P_BRANDS,
        "brand_w": dict(sorted(brand_w.items(), key=lambda x: -x[1])),
        "brand_buys": dict(bc.most_common()),
        "hot_w": dict(sorted(hot_w.items(), key=lambda x: -x[1])),
        "m_mean": m_mean,
        "m_sd": m_sd,
        "tag_w": dict(sorted(tag_w.items(), key=lambda x: -x[1])),
    }
    json.dump(prof, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in prof.items() if k not in ("hot_w",)}, ensure_ascii=False, indent=1))
    print("hot 상위:", list(prof["hot_w"].items())[:15])


if __name__ == "__main__":
    main()
