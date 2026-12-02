# Yahoo proxy for pre- and post-market data

Twelve Data's free key has no extended hours. Yahoo has them for free, but browsers can't read Yahoo from another site.
This tiny Cloudflare Worker passes chart requests through and adds the header that allows it. The free Workers plan gives 100,000 requests a day.

## Setup (about 5 minutes, once)
1. Sign up at https://dash.cloudflare.com/sign-up (free plan, no card).
2. In the dashboard open **Workers & Pages** → **Create** → **Create Worker** (the "Hello World" starter). Name it, for example `portal-yahoo`, and press **Deploy**.
3. Press **Edit code**, delete everything in `worker.js`, paste the contents of [`yahoo-proxy.js`](yahoo-proxy.js), and press **Deploy**.
4. Copy the worker address, like `https://portal-yahoo.<your-name>.workers.dev`.
5. In the portal open ⚙ Settings, paste it into **Yahoo proxy URL** and save.

Check: opening `https://portal-yahoo.<your-name>.workers.dev/chart/AAPL?interval=1d&range=5d` should show JSON.

The worker only forwards `GET /chart/<ticker>` with `interval`, `range` and `includePrePost`, and caches answers for 20 seconds (intraday) or 5 minutes (daily and longer).
