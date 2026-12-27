# portal

A personal, noise-free charting page: candles, chosen indicators, a local watchlist. No accounts, no feeds, no ads.

**Live:** https://cryptoboomeu.github.io/portal/

## Data
- Crypto: Binance public API (Bybit as a fallback), no key needed. Tickers like `BTCUSDT` or just `BTC`.
- US stocks: [Twelve Data](https://twelvedata.com/register) free key (800 requests a day), pasted into ⚙ Settings. The key stays in your browser's localStorage.

## Features
- Timeframes 15m, 1H, 4H, 1D, 1W, 1M.
- Indicators: volume, SMA (2), EMA, Bollinger Bands, RSI, Stochastic, MACD; periods in ⚙.
- Custom indicators (ƒx): JavaScript scripts that draw lines, histograms and buy/sell arrows, with signal statistics compared to any bar. Statistics on history, not trading advice.
- 1 to 5 screens of the same ticker, each with its own timeframe, indicators and scale (triple-screen style). Click a screen to select it; the toolbar edits the selected screen.
- Strategies on the chart (ƒx menu): the rules of the Telegram bot with a green/red background, LONG/SHORT labels and a table with the current state and the result on the loaded history after fees. A label with "?" means the candle has not closed yet. On the chart: the eye hides and shows the strategy, the gear opens the settings (every length, filter, stop, position size, cost and color), the cross removes it. Settings are kept per screen in the browser; "Bot settings" brings the defaults back. They never change the Telegram bot.
- Smart Money strategy, for BTC on 4H. Long: the 1D structure points up, a wick takes an older 4H swing low and price closes back above it (sweep), then a 4H candle closes above the last swing high (MSS or BOS). The stop stands just behind the sweep, the exit is the opposite structure break. Shorts mirror it with half of the account. It is only on the chart, not in the Telegram bot. For crypto it loads 6,000 candles on 15m, 1H and 4H, because signals are rare. In tests from 2018 the longs earned less than bot system 1, the shorts showed no edge, and other timeframes did not work.
- 16-hour candles for crypto, built from 8-hour ones and counted like in the bot.
- Indicator panes move up and down with the ▲▼ buttons on each pane.
- Timeframe, indicators and number of screens are picked from dropdown menus.
- Arithmetic or logarithmic scale for each pane separately: the `log` button at the bottom right of every pane.
- Watchlist saved locally.
- Drawing tools on the left toolbar (a row on phones): trend line, ray, extended line, arrow, horizontal and vertical lines, parallel channel, regression trend, pitchfork, Fib retracement, trend-based Fib extension, Fib time zones, Fib speed fan, Gann fan, rectangle, ellipse, triangle, brush, text, price label, price/date ranges, long and short positions. Click the small corner arrow (or long-press) to pick a tool in a group. Click to place points or drag; select a drawing to move it, drag its handles, change color, width, dash or delete it. Magnet snaps to open/high/low/close; Ctrl+Z undoes, Del deletes. Drawings are saved per ticker and show on every timeframe and screen.

## BTC signals in Telegram
`signals/` is a separate indicator for BTC/USDC. GitHub Actions runs it after the closes at 00:00, 08:00 and 16:00 UTC; it messages only on a change of position, plus a Monday summary and a report after the last day of each month (`report.py`: result of all accounts together, trades, delays, and a repeat of the month by the rules from a saved snapshot to check that nothing went wrong). A pinned legend in the chat lists the settings of each account. It keeps paper accounts on the `bot-state` branch and has no exchange keys. Statistics on history, not trading advice.

- System 1, daily, long only, 2700 USDC. Long when at least two hold: close above SMA100; EMA20 above EMA100; a close above the 50-day high, until a close below the 25-day low. Otherwise in USDC. Emergency stop 15% below entry.
- System 2, long and short: EMA15 crosses EMA50 up, go long with the whole account; down, go short with half of it. No stop. It runs on 24-hour and 16-hour bars with 1350 USDC each. The 16-hour bars are counted from 1970 without a daily restart, so a chart that restarts bars at midnight can differ. Messages also say whether the weekly EMA20 x EMA50 agrees; this does not change the signals.
- System 3, daily, long and short, 2700 USDC (paper account 4). The last two swing highs and two swing lows (8 candles on each side) give a channel or a triangle, with lines straight on a log scale. A close above the upper line opens a long with the whole account, a close below the lower line a short with half of it. The stop stands at the last swing on the other side, at least 0.5 ATR from entry. A figure is dropped when its lines meet or when it is extended further than its own length.
- Setup: create a bot with [@BotFather](https://t.me/BotFather) and save its token as the repository secret `TELEGRAM_BOT_TOKEN`. Send the bot any message, run the "BTC signals" workflow in `chat-id` mode, and save the number it replies with as `TELEGRAM_CHAT_ID`. Run the workflow once in `run` mode.
- Try it: `python3 signals/bot.py --dry-run`. Tests: `python3 -m unittest discover signals`.

Single static file (`index.html`) using [Lightweight Charts](https://github.com/tradingview/lightweight-charts) 5.0.9.

![strategy](docs/strategy-1d.png)

![channel and triangle breakout](docs/strategy-figures.png)

![smart money](docs/strategy-smc.png)

![desktop](docs/screenshot-desktop.png)

![drawing tools](docs/drawing-tools.png)
