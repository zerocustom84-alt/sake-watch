#!/usr/bin/env python3
"""사케 도감 즐겨찾기 동기화·알림 찜 패치 (2026-12-13)

도감 페이지(template.html 또는 만들어진 index.html)에 다음을 넣는다.
  1) 사람마다 '찜 코드' 칸으로 나눈 즐겨찾기 동기화 (폰·컴퓨터 같은 목록, 친구는 자기 칸)
     - 보관함: https://sake-fav.zerocustom84.workers.dev/f/<코드>  (안 되면 이 기기 저장만으로 그대로 동작)
  2) 알림의 「☆ 도감 찜」 링크 처리:  ?fav=s:<사케무라 주소> / o:<오사케다 주소> / d:<사케도 주소>
     → 그 술을 ★로 담고 그 술 화면을 연다
  3) 「🔗 기기 연결」 버튼: 다른 기기에서 열 링크(?u=<코드>) 복사·공유
이미 들어가 있으면 아무것도 안 한다(여러 번 돌려도 안전). 기준 문장을 못 찾으면 고치지 않고 실패를 알린다.

사용: python3 fav_patch.py <html 파일> [<html 파일> ...]
"""
import sys

MARK = "/*fav-sync-v1*/"

CSS = """
/*fav-sync-v1 css*/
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
"""

BTN = ' <button class="reset" id="fav-link" type="button" title="폰·컴퓨터 즐겨찾기 연결">🔗 기기 연결</button>'

SAVE_OLD = "function saveFav() { try { localStorage.setItem(FKEY, JSON.stringify({ i: [...favSet.i], b: [...favSet.b], s: [...favSet.s] })); } catch (e) {} }"
SAVE_NEW = "function saveFav() { try { localStorage.setItem(FKEY, JSON.stringify({ i: [...favSet.i], b: [...favSet.b], s: [...favSet.s] })); } catch (e) {} favDirty = true; favPush(); }"

MODULE = r"""
  /*fav-sync-v1*/
  // 즐겨찾기 동기화: 사람마다 '찜 코드' 칸으로 나눠 폰·컴퓨터가 같은 즐겨찾기를 봐요(로그인 없음).
  // 보관함이 안 되면 예전처럼 이 기기에만 저장돼요. 알림의 「☆ 도감 찜」(?fav=…)도 여기서 받아요.
  const FSYNC = 'https://sake-fav.zerocustom84.workers.dev/f/';
  const UKEY = 'sakeDogamUser', SYNCED = 'sakeDogamFavSynced';
  const codeOk = c => /^[A-Za-z0-9_-]{16,40}$/.test(c || '');
  const newCode = () => { const A = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789', a = new Uint8Array(20); crypto.getRandomValues(a); return Array.from(a, x => A[x % A.length]).join(''); };
  let favUser = ''; try { favUser = localStorage.getItem(UKEY) || ''; } catch (e) {}
  if (!codeOk(favUser)) { favUser = newCode(); try { localStorage.setItem(UKEY, favUser); } catch (e) {} }
  let favDirty = false, favPushT = null, favBusy = false, favMap = null, favOnline = null;
  const favPack = () => ({ i: [...favSet.i], b: [...favSet.b], s: [...favSet.s] });
  function favNorm() {
    if (!favMap) { favMap = new Map(); ROWS.forEach(r => { const k = favI(r); favMap.set(k, k); if (r.h) favMap.set('s:' + r.h, k); if (r.oh) favMap.set('o:' + r.oh, k); if (r.dh) favMap.set('d:' + r.dh, k); if (r.dk) favMap.set('d:' + r.dk, k); }); }
    [...favSet.i].forEach(x => { const k = favMap.get(x); if (k && k !== x) { favSet.i.delete(x); favSet.i.add(k); } });
  }
  function favPush() {
    clearTimeout(favPushT);
    favPushT = setTimeout(() => {
      fetch(FSYNC + favUser, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(favPack()) })
        .then(r => { if (r.ok) { favDirty = false; favOnline = true; try { localStorage.setItem(SYNCED, favUser); } catch (e) {} } })
        .catch(() => { favOnline = false; });
    }, 600);
  }
  function favPull() {
    if (favBusy || favDirty) return; favBusy = true;
    fetch(FSYNC + favUser, { cache: 'no-store' }).then(r => r.ok ? r.json() : null).then(v => {
      if (!v || favDirty) return;
      favOnline = true;
      const before = JSON.stringify(favPack());
      let synced = ''; try { synced = localStorage.getItem(SYNCED) || ''; } catch (e) {}
      if (synced !== favUser) { ['i', 'b', 's'].forEach(k => (v[k] || []).forEach(x => favSet[k].add(x))); favNorm(); favDirty = true; favPush(); }   // 처음 연결: 이 기기 것과 합치기
      else { ['i', 'b', 's'].forEach(k => { favSet[k].clear(); (v[k] || []).forEach(x => favSet[k].add(x)); }); favNorm(); }
      if (JSON.stringify(favPack()) !== before) {
        try { localStorage.setItem(FKEY, JSON.stringify(favPack())); } catch (e) {}
        favLabel(); render();
      }
    }).catch(() => { favOnline = false; }).finally(() => { favBusy = false; });
  }
  function favToast(msg) {
    let t = document.getElementById('favtoast');
    if (!t) { t = document.createElement('div'); t.id = 'favtoast'; t.setAttribute('role', 'status'); document.body.appendChild(t); }
    t.textContent = msg; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2600);
  }
  function favLinkBox() {
    const url = location.origin + location.pathname + '?u=' + favUser;
    const box = document.createElement('div'); box.id = 'favlink';
    box.innerHTML = `<div class="fl-box" role="dialog" aria-modal="true" aria-label="기기 연결">
      <h3>🔗 폰·컴퓨터 즐겨찾기 연결</h3>
      <p>다른 기기(폰이나 컴퓨터)에서 아래 링크를 한 번 열면, 두 기기가 같은 ★ 즐겨찾기를 봐요.</p>
      <input id="fl-url" readonly value="${url}">
      <div class="fl-row"><button class="pri" id="fl-copy" type="button">링크 복사</button>${navigator.share ? '<button id="fl-share" type="button">공유</button>' : ''}<button id="fl-close" type="button">닫기</button></div>
      <p>이 링크는 내 칸 열쇠예요. 친구에게는 주지 말고, 친구는 그냥 도감을 열면 자기 칸이 따로 생겨요.</p>
      <div class="fl-st">${favOnline === false ? '지금은 보관함에 연결이 안 돼서 이 기기에만 저장돼요.' : '내 찜 코드 끝자리 ' + favUser.slice(-4)}</div></div>`;
    const close = () => box.remove();
    box.addEventListener('click', e => { if (e.target === box) close(); });
    document.body.appendChild(box);
    box.querySelector('#fl-close').onclick = close;
    box.querySelector('#fl-copy').onclick = () => {
      const inp = box.querySelector('#fl-url');
      (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(() => favToast('링크를 복사했어요'))
        .catch(() => { inp.select(); try { document.execCommand('copy'); favToast('링크를 복사했어요'); } catch (e) { favToast('링크를 길게 눌러 복사해 주세요'); } });
    };
    const sh = box.querySelector('#fl-share'); if (sh) sh.onclick = () => navigator.share({ title: '사케 도감 내 즐겨찾기', url }).catch(() => {});
  }
  function favInit() {
    let q; try { q = new URLSearchParams(location.search); } catch (e) { q = new Map(); }
    const u = q.get('u'), f = q.get('fav');
    if (codeOk(u) && u !== favUser) {
      favUser = u; try { localStorage.setItem(UKEY, u); localStorage.removeItem(SYNCED); } catch (e) {}
      favToast('이 기기를 연결했어요. 같은 즐겨찾기가 보여요');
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
    const lb = document.getElementById('fav-link'); if (lb) lb.onclick = favLinkBox;
    favPull();
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') favPull(); });
  }
"""

INIT_OLD = "    if (Math.abs(y - lastY) > 8) lastY = y;\n  }, { passive: true });\n"
INIT_NEW = INIT_OLD + "  favInit();\n"


def patch(path):
    s = open(path, encoding="utf-8").read()
    if MARK in s:
        print(f"{path}: 이미 적용돼 있음")
        return True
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
    print(f"{path}: 즐겨찾기 동기화·알림 찜 적용")
    return True


if __name__ == "__main__":
    ok = all(patch(p) for p in sys.argv[1:])
    sys.exit(0 if ok else 1)
