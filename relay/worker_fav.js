// sake-fav: 사케 도감 즐겨찾기 보관함 (Cloudflare Worker + KV, 바인딩 이름 FAV)
// 사람마다 '찜 코드'(16~40자) 칸에 즐겨찾기 목록을 저장해 폰·컴퓨터가 같은 목록을 보게 한다.
//   GET  /f/<코드>  → {"i":[술],"b":[브랜드],"s":[가게],"t":시각}
//   PUT  /f/<코드>  ← {"i":[...],"b":[...],"s":[...]}
// 코드를 아는 사람만 그 칸을 읽고 쓸 수 있다(코드가 곧 열쇠). 다른 정보는 저장하지 않는다.
const OK = /^[A-Za-z0-9_-]{16,40}$/;
const H = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET,PUT,OPTIONS",
  "access-control-allow-headers": "content-type",
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
};
const out = (body, status = 200) => new Response(typeof body === "string" ? body : JSON.stringify(body), { status, headers: H });

export default {
  async fetch(req, env) {
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: H });
    const m = new URL(req.url).pathname.match(/^\/f\/([^/]+)$/);
    if (!m || !OK.test(m[1])) return out({ error: "bad code" }, 400);
    const key = "fav:" + m[1];
    if (req.method === "GET") {
      return out((await env.FAV.get(key)) || '{"i":[],"b":[],"s":[]}');
    }
    if (req.method === "PUT") {
      const t = await req.text();
      if (t.length > 300000) return out({ error: "too big" }, 413);
      let v;
      try { v = JSON.parse(t); } catch { return out({ error: "bad json" }, 400); }
      const clean = {};
      for (const k of ["i", "b", "s"]) {
        const a = Array.isArray(v && v[k]) ? v[k] : [];
        clean[k] = [...new Set(a.filter(x => typeof x === "string" && x.length > 0 && x.length <= 300))].slice(0, 5000);
      }
      clean.t = Date.now();
      await env.FAV.put(key, JSON.stringify(clean));
      return out({ ok: true, t: clean.t });
    }
    return out({ error: "method" }, 405);
  },
};
