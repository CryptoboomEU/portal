// Cloudflare Worker: read-only proxy to Yahoo Finance charts for the portal.
// Yahoo has free extended-hours (pre/post market) data but does not allow
// browsers on other sites to read it (no CORS). This worker adds CORS and a short cache.
// Only GET /chart/<TICKER>?interval=..&range=..&includePrePost=.. is forwarded.
export default {
  async fetch(req, env, ctx) {
    const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET, OPTIONS' };
    if (req.method === 'OPTIONS') return new Response(null, { headers: cors });
    const u = new URL(req.url);
    const m = u.pathname.match(/^\/chart\/([A-Za-z0-9.\-^=]{1,20})$/);
    if (req.method !== 'GET' || !m) return new Response('Use /chart/TICKER', { status: 404, headers: cors });
    const q = new URLSearchParams();
    for (const k of ['interval', 'range', 'includePrePost']) if (u.searchParams.has(k)) q.set(k, u.searchParams.get(k));
    const path = `/v8/finance/chart/${encodeURIComponent(m[1])}?${q}`;
    const ttl = /m$/.test(q.get('interval') || '') ? 20 : 300;
    const key = new Request('https://cache.local' + path);
    let r = await caches.default.match(key);
    if (!r) {
      for (const host of ['https://query1.finance.yahoo.com', 'https://query2.finance.yahoo.com']) {
        r = await fetch(host + path, { headers: { 'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json' } });
        if (r.ok) break;
      }
      r = new Response(r.body, r);
      r.headers.set('Cache-Control', `public, max-age=${ttl}`);
      if (r.ok) ctx.waitUntil(caches.default.put(key, r.clone()));
    }
    const out = new Response(r.body, r);
    for (const k in cors) out.headers.set(k, cors[k]);
    return out;
  }
};
