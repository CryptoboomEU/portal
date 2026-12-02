# portal

A personal, noise-free charting page: candles, chosen indicators, a local watchlist. No accounts, no feeds, no ads.

**Live:** https://cryptoboomeu.github.io/portal/

## Data
- Crypto: Binance public API (Bybit as a fallback), no key needed. Tickers like `BTCUSDT` or just `BTC`.
- US stocks with pre- and post-market: Yahoo through your own free Cloudflare Worker, see [worker/README.md](worker/README.md). Pre-market is shaded orange and post-market blue on 15m and 1H; the watchlist marks PRE/POST prices.
- US stocks without the worker: [Twelve Data](https://twelvedata.com/register) free key (800 requests a day), pasted into ⚙ Settings. The key stays in your browser's localStorage.

## Features
- Timeframes 15m, 1H, 4H, 1D, 1W, 1M.
- Indicators: volume, SMA (2), EMA, Bollinger Bands, RSI, Stochastic, MACD; periods in ⚙.
- Custom indicators (ƒx): JavaScript scripts that draw lines, histograms and buy/sell arrows, with signal statistics compared to any bar. Statistics on history, not trading advice.
- 1 to 5 screens of the same ticker, each with its own timeframe, indicators and scale (triple-screen style). Click a screen to select it; the toolbar edits the selected screen.
- Indicator panes move up and down with the ▲▼ buttons on each pane.
- Timeframe, indicators and number of screens are picked from dropdown menus.
- Arithmetic or logarithmic scale for each pane separately: the `log` button at the bottom right of every pane.
- Watchlist saved locally.
- Drawing tools on the left toolbar (a row on phones): trend line, ray, extended line, arrow, horizontal and vertical lines, parallel channel, regression trend, pitchfork, Fib retracement, trend-based Fib extension, Fib time zones, Fib speed fan, Gann fan, rectangle, ellipse, triangle, brush, text, price label, price/date ranges, long and short positions. Click the small corner arrow (or long-press) to pick a tool in a group. Click to place points or drag; select a drawing to move it, drag its handles, change color, width, dash or delete it. Magnet snaps to open/high/low/close; Ctrl+Z undoes, Del deletes. Drawings are saved per ticker and show on every timeframe and screen.

Single static file (`index.html`) using [Lightweight Charts](https://github.com/tradingview/lightweight-charts) 5.0.9.

![desktop](docs/screenshot-desktop.png)

![drawing tools](docs/drawing-tools.png)
