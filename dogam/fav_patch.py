#!/usr/bin/env python3
"""사케 도감 즐겨찾기 동기화·알림 찜 패치 v2 (2026-12-13 밤) — v1이 들어간 html도 v2로 올려 줌

도감 페이지(template.html 또는 만들어진 index.html)에 다음을 넣는다.
  1) 사람마다 '찜 코드' 칸으로 나눈 즐겨찾기 동기화 (폰·컴퓨터 같은 목록, 친구는 자기 칸)
     - 보관함: https://sake-fav.zerocustom84.workers.dev/f/<코드>  (안 되면 이 기기 저장만으로 그대로 동작)
  2) 알림의 「☆ 도감 찜」 링크 처리:  ?fav=s:<사케무라 주소> / o:<오사케다 주소> / d:<사케도 주소>
     → 그 술을 ★로 담고 그 술 화면을 연다
  3) 「🔗 기기 연결」 버튼: 열쇠 링크(?u=<코드>) 복사·카톡 보내기 — 다른 기기 연결·기록 지운 뒤 되찾기
     첫 ★ 때 한 번 안내 창, 링크를 안 남겼으면 버튼에 빨간 점. 알림 링크(?u=…&fav=…)로 연 기기는 알림이 곧 열쇠
  4) 3자 합치기: 오래 안 연 기기가 다른 기기에서 담은 것을 덮어쓰지 않음
이미 들어가 있으면 아무것도 안 한다(여러 번 돌려도 안전). 기준 문장을 못 찾으면 고치지 않고 실패를 알린다.

사용: python3 fav_patch.py <html 파일> [<html 파일> ...]
"""
import sys

MARK = "/*fav-sync-v2*/"
V1 = "/*fav-sync-v1*/"   # 알림 프로그램(sake_watch.py)이 이 표시로 찜 버튼을 켬 → v2에도 남겨 둠

CSS = """
/*fav-sync-v2 css*/
#favtoast { position: fixed; left: 50%; bottom: 72px; transform: translateX(-50%); z-index: 9998; background: var(--ink); color: var(--surface); padding: 10px 16px; border-radius: 12px; font-weight: 800; font-size: 14.5px; box-shadow: 0 6px 22px rgba(0,0,0,.25); max-width: calc(100vw - 32px); text-align: center; opacity: 0; transition: opacity .2s; pointer-events: none; }
#favtoast.show { opacity: 1; }
#favlink { position: fixed; inset: 0; z-index: 9997; background: rgba(0,0,0,.45); display: flex; align-items: center; justify-content: center; padding: 16px; }
#favlink .fl-box { background: var(--surface); color: var(--ink); border-radius: 14px; padding: 18px; width: min(460px, 100%); display: grid; gap: 10px; box-shadow: 0 10px 30px rgba(0,0,0,.3); }
#favlink h3 { margin: 0; font-size: 17px; font-weight: 800; }
#favlink p { margin: 0; font-size: 13.5px; font-weight: 600; color: var(--muted); line-height: 1.5; }
#favlink input { width: 100%; box-sizing: border-box; font: inherit; font-size: 13px; font-weight: 600; padding: 9px 10px; border: 1.5px solid var(--line); border-radius: 9px; background: var(--bg); color: var(--ink); }
#favlink .fl-row { display: flex; gap: 8px; flex-wrap: wrap; }
#favlink button { font: inherit; font-weight: 800; font-size: 14px; padding: 9px 14px; border-radius: 9px; border: 1.5px solid var(--line); background: var(--surface); color: var(--ink); cursor: pointer; }
#favlink button.pri { background: var(--ink); color: var(--surface); border-color: var(--ink); }
#favlink .fl-st { font-size: 12.5px; font-weight: 700; color: var(--muted); }
#fav-link.need::after { content: ''; display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #e5484d; margin-left: 5px; vertical-align: middle; }
"""

BTN = ' <button class="reset" id="fav-link" type="button" title="즐겨찾기 열쇠 링크(다른 기기 연결·되찾기)">🔗 기기 연결</button>'

SAVE_OLD = "function saveFav() { try { localStorage.setItem(FKEY, JSON.stringify({ i: [...favSet.i], b: [...favSet.b], s: [...favSet.s] })); } catch (e) {} }"
SAVE_NEW = "function saveFav() { try { localStorage.setItem(FKEY, JSON.stringify({ i: [...favSet.i], b: [...favSet.b], s: [...favSet.s] })); } catch (e) {} favPush(); favKeyNudge(); }"

MODULE = r"""
  /*fav-sync-v1*/ /*fav-sync-v2*/
  // 즐겨찾기 동기화: 사람마다 '찜 코드' 칸으로 나눠 폰·컴퓨터가 같은 즐겨찾기를 봐요(로그인 없음).
  // 보관함이 안 되면 예전처럼 이 기기에만 저장돼요. 알림의 「☆ 도감 찜」(?u=…&fav=…)도 여기서 받아요.
  // 합치기는 3자 비교(보관함·이 기기·지난번 맞춘 상태)라서, 오래 안 연 기기가 다른 기기에서 담은 것을 지우지 않아요.
  const FSYNC = 'https://sake-fav.zerocustom84.workers.dev/f/';
  const UKEY = 'sakeDogamUser', SYNCED = 'sakeDogamFavSynced', BASE = 'sakeDogamFavBase', KEYOK = 'sakeDogamKeySaved', ASKED = 'sakeDogamKeyAsked';
  const lsGet = k => { try { return localStorage.getItem(k) || ''; } catch (e) { return ''; } };
  const lsSet = (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) {} };
  const codeOk = c => /^[A-Za-z0-9_-]{16,40}$/.test(c || '');
  const newCode = () => { const A = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789', a = new Uint8Array(20); crypto.getRandomValues(a); return Array.from(a, x => A[x % A.length]).join(''); };
  let favUser = lsGet(UKEY);
  if (!codeOk(favUser)) { favUser = newCode(); lsSet(UKEY, favUser); }
  let favDirty = false, favT = null, favBusy = false, favAgain = false, favMap = null, favOnline = null;
  const favPack = () => ({ i: [...favSet.i], b: [...favSet.b], s: [...favSet.s] });
  const favSig = p => ['i', 'b', 's'].map(k => [...new Set(p[k] || [])].sort().join('\u0001')).join('\u0002');
  const favCount = () => favSet.i.size + favSet.b.size + favSet.s.size;
  function favNorm() {
    if (!favMap) { favMap = new Map(); ROWS.forEach(r => { const k = favI(r); favMap.set(k, k); if (r.h) favMap.set('s:' + r.h, k); if (r.oh) favMap.set('o:' + r.oh, k); if (r.dh) favMap.set('d:' + r.dh, k); if (r.dk) favMap.set('d:' + r.dk, k); }); }
    [...favSet.i].forEach(x => { const k = favMap.get(x); if (k && k !== x) { favSet.i.delete(x); favSet.i.add(k); } });
  }
  function favPush() { favDirty = true; clearTimeout(favT); favT = setTimeout(favSync, 600); }
  function favSync() {
    if (favBusy) { favAgain = true; return; }
    favBusy = true; favAgain = false;
    const me = favUser;
    fetch(FSYNC + me, { cache: 'no-store' }).then(r => r.ok ? r.json() : Promise.reject(r.status)).then(v => {
      if (me !== favUser) return;
      favOnline = true;
      const loc = favPack(), before = favSig(loc);
      let base = null; if (lsGet(SYNCED) === me) { try { base = JSON.parse(lsGet(BASE) || 'null'); } catch (e) {} }
      ['i', 'b', 's'].forEach(k => {
        const R = new Set(v[k] || []), L = new Set(loc[k]);
        if (!base) L.forEach(x => R.add(x));                       // 처음 연결: 이 기기 것과 합치기
        else { const B = new Set(base[k] || []); L.forEach(x => { if (!B.has(x)) R.add(x); }); B.forEach(x => { if (!L.has(x)) R.delete(x); }); }
        favSet[k].clear(); R.forEach(x => favSet[k].add(x));
      });
      favNorm(); favDirty = false;
      const now = favPack(), nowJ = JSON.stringify(now);
      if (favSig(now) !== before) { lsSet(FKEY, nowJ); favLabel(); render(); }
      const done = () => { lsSet(SYNCED, me); lsSet(BASE, nowJ); };
      if (favSig(now) === favSig(v)) { done(); return; }
      return fetch(FSYNC + me, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: nowJ }).then(r => { if (!r.ok) throw r.status; done(); });
    }).catch(() => { favOnline = false; }).finally(() => { favBusy = false; if (favAgain) setTimeout(favSync, 50); favKeyNudge(); });
  }
  function favToast(msg) {
    let t = document.getElementById('favtoast');
    if (!t) { t = document.createElement('div'); t.id = 'favtoast'; t.setAttribute('role', 'status'); document.body.appendChild(t); }
    t.textContent = msg; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2600);
  }
  // 열쇠 링크 보관: 담은 게 생겼는데 아직 링크를 어디에도 안 남겼으면 버튼에 빨간 점 + 처음 한 번 안내 창
  function favDot() { const lb = document.getElementById('fav-link'); if (lb) lb.classList.toggle('need', favOnline === true && !lsGet(KEYOK) && favCount() > 0); }
  function favKeyNudge() {
    favDot();
    if (favOnline !== true || lsGet(KEYOK) || lsGet(ASKED) || favCount() === 0 || document.getElementById('favlink')) return;
    lsSet(ASKED, '1'); setTimeout(() => favLinkBox(true), 900);
  }
  function favLinkBox(first) {
    const url = location.origin + location.pathname + '?u=' + favUser;
    const box = document.createElement('div'); box.id = 'favlink';
    const st = () => favOnline === false ? '지금은 보관함에 연결이 안 돼서 이 기기에만 저장돼요.' : (lsGet(KEYOK) ? '✓ 열쇠 링크를 남겨 두셨어요 · 코드 끝자리 ' : '아직 열쇠 링크를 안 남겼어요 · 코드 끝자리 ') + favUser.slice(-4);
    box.innerHTML = `<div class="fl-box" role="dialog" aria-modal="true" aria-label="즐겨찾기 열쇠 링크">
      <h3>${first ? '★ 첫 즐겨찾기! 열쇠 링크를 남겨 두세요' : '🔗 내 즐겨찾기 열쇠 링크'}</h3>
      <p>아래 링크가 내 즐겨찾기 칸의 열쇠예요. 카톡 '나와의 채팅'에 한 번 보내 두면<br>① 다른 기기(폰·컴퓨터)에서 열어 같은 목록을 보고<br>② 방문 기록·쿠키를 지워도 이 링크를 열면 그대로 되찾아요.</p>
      <input id="fl-url" readonly value="${url}">
      <div class="fl-row">${navigator.share ? '<button class="pri" id="fl-share" type="button">카톡 등으로 보내기</button>' : ''}<button ${navigator.share ? '' : 'class="pri" '}id="fl-copy" type="button">링크 복사</button><button id="fl-close" type="button">${first ? '나중에' : '닫기'}</button></div>
      <p>친구에게는 주지 마세요. 친구는 그냥 도감을 열면 자기 칸이 따로 생겨요.</p>
      <div class="fl-st">${st()}</div></div>`;
    const close = () => box.remove();
    const saved = msg => { lsSet(KEYOK, '1'); favDot(); box.querySelector('.fl-st').textContent = st(); favToast(msg); };
    box.addEventListener('click', e => { if (e.target === box) close(); });
    document.body.appendChild(box);
    box.querySelector('#fl-close').onclick = close;
    box.querySelector('#fl-copy').onclick = () => {
      const inp = box.querySelector('#fl-url');
      (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(() => saved('복사했어요 · 카톡 나와의 채팅에 붙여 두세요'))
        .catch(() => { inp.select(); try { if (!document.execCommand('copy')) throw 0; saved('복사했어요 · 카톡 나와의 채팅에 붙여 두세요'); } catch (e) { favToast('링크를 길게 눌러 복사해 주세요'); } });
    };
    const sh = box.querySelector('#fl-share'); if (sh) sh.onclick = () => navigator.share({ title: '사케 도감 내 즐겨찾기 열쇠', url }).then(() => saved('보냈어요 · 이 링크로 언제든 되찾아요')).catch(() => {});
  }
  function favInit() {
    let q; try { q = new URLSearchParams(location.search); } catch (e) { q = new Map(); }
    const u = q.get('u'), f = q.get('fav');
    if (codeOk(u)) {
      if (u !== favUser) { favUser = u; lsSet(UKEY, u); lsSet(SYNCED, null); lsSet(BASE, null); if (!f) favToast('이 기기를 연결했어요. 같은 즐겨찾기가 보여요'); }
      lsSet(KEYOK, f ? 'alert' : '1');   // 링크를 열었다 = 열쇠가 어딘가(카톡·알림)에 남아 있음
    }
    let hash = location.hash;
    if (f && /^[sod]:.{1,300}$/.test(f)) {
      favNorm();
      const k = favMap.get(f) || f;
      favSet.i.add(k); saveFav(); favLabel();
      const r = ROWS.find(x => favI(x) === k);
      if (r) hash = '#item-' + r.i;
      favToast(r ? '★ 즐겨찾기에 담았어요' : '★ 담았어요 · 도감에 들어오면 보여요');
    }
    if (u || f) { try { history.replaceState(null, '', location.pathname + hash); } catch (e) {} }
    const lb = document.getElementById('fav-link'); if (lb) lb.onclick = () => favLinkBox(false);
    favDot(); favSync();
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') favSync(); });
  }
"""

INIT_OLD = "    if (Math.abs(y - lastY) > 8) lastY = y;\n  }, { passive: true });\n"
INIT_NEW = INIT_OLD + "  favInit();\n"


V1_BTN = ' <button class="reset" id="fav-link" type="button" title="폰·컴퓨터 즐겨찾기 연결">🔗 기기 연결</button>'
V1_SAVE = "function saveFav() { try { localStorage.setItem(FKEY, JSON.stringify({ i: [...favSet.i], b: [...favSet.b], s: [...favSet.s] })); } catch (e) {} favDirty = true; favPush(); }"
V1_END = "    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') favPull(); });\n  }\n"


def strip_v1(s, path):
    """v1(12/13 첫판)이 들어간 html에서 v1 조각을 걷어 내 원래 모양으로 되돌린다. 못 하면 None."""
    import re
    a = s.find("\n  /*fav-sync-v1*/\n")
    b = s.find(V1_END, a)
    css = re.search(r"\n/\*fav-sync-v1 css\*/.*?(?=</style>\n</head>)", s, re.S)
    if a < 0 or b < 0 or not css or s.count(V1_BTN) != 1 or s.count(V1_SAVE) != 1 or s.count(INIT_NEW) != 1:
        print(f"{path}: v1을 걷어 낼 기준을 못 찾음 → 고치지 않음")
        return None
    s = s[:a] + "\n" + s[b + len(V1_END):]
    s = s[:css.start()] + s[css.end():]
    return s.replace(V1_BTN, "", 1).replace(V1_SAVE, SAVE_OLD, 1).replace(INIT_NEW, INIT_OLD, 1)


def patch(path):
    s = open(path, encoding="utf-8").read()
    if MARK in s:
        print(f"{path}: 이미 적용돼 있음(v2)")
        return True
    if V1 in s:
        s = strip_v1(s, path)
        if s is None:
            return False
        print(f"{path}: v1 → v2로 올림")
    steps = [
        ("</style>\n</head>", CSS + "</style>\n</head>"),
        ('<span id="fav-lab">★ 즐겨찾기만</span></label>', '<span id="fav-lab">★ 즐겨찾기만</span></label>' + BTN),
        (SAVE_OLD, SAVE_NEW),
        ("  const favB = b => b.bj || b.b;\n", "  const favB = b => b.bj || b.b;\n" + MODULE),
        (INIT_OLD, INIT_NEW),
    ]
    for old, _ in steps:
        if s.count(old) != 1:
            print(f"{path}: 기준 문장을 못 찾음({s.count(old)}개) → 고치지 않음: {old[:60]!r}")
            return False
    for old, new in steps:
        s = s.replace(old, new, 1)
    open(path, "w", encoding="utf-8").write(s)
    print(f"{path}: 즐겨찾기 동기화·알림 찜 v2 적용")
    return True


if __name__ == "__main__":
    ok = all(patch(p) for p in sys.argv[1:])
    sys.exit(0 if ok else 1)
