# ATHENA — research charter v0 (2026-12-06)

Status: initialization, not deployed. Owner: user; ROOT: ChatGPT.
Scope: BTC/USDT first, 5m and 15m initially, UTC storage / UTC+8 presentation. These are engineering defaults, not approved trading parameters.
Hard gates: no real trading, no exchange credentials, no paid API, no new spending, no merge into Orion main. Public read-only data only, subject to terms and regional access. Keep Athena isolated under athena/ on this temporary branch; migrate to a dedicated private repository if available.

## Modules
- FLOW: https://github.com/flowsurface-rs/flowsurface (desktop reference); https://github.com/ccxt/ccxt (public market data). Distinguish resting quote notional, aggressor trade flow, open interest and liquidation; timestamp, sequence, freshness, gap and venue validation required. Never infer executed flow from resting book alone. Initial read-only probe: https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=5
- LAB: https://github.com/microsoft/RD-Agent and https://github.com/freqtrade/freqtrade. RD-Agent's model backend and compute may have costs; do not activate until zero incremental cost verified. Baselines first, then frozen hypotheses, chronological train/validation/test, walk-forward, fees, slippage, funding where relevant, no lookahead, compare against buy-and-hold and flat. Report failures and multiple-testing risk.
- MACRO: https://github.com/openbq-org/OpenBB. V5 changed providers, including removal of yfinance integration. Federal Reserve, ECB, OECD, IMF, CBOE are candidates; FRED/EIA require keys. Verify provider terms, timestamps, market hours, revisions, delays, missing values. Watch BTC, Nasdaq, dollar index, US 10Y yield, gold and event calendar. No free real-time coverage assumed.
- KRONOS: https://github.com/shiyu-coder/Kronos. Before model execution verify weights/license, compute, pretraining cutoff and leakage. Benchmark against last close and simple historical-return baselines on truly out-of-sample data. Quantify prediction interval coverage and error; no claims of profit or reliable direction.

## Evidence M0
- Original aggregator https://wall-street-leaked.pages.dev/ and /agents.txt could not be reopened during this session; reviewed upstream sources independently.
- GitHub branch created from main; main not edited. No separate repository creation action exposed.
- smoke.py: executed locally in assistant sandbox, 9 synthetic unit tests passed. Repository readback matched submitted source. No historical strategy backtest or live market validation performed.
- Public BTC orderbook request failed in sandbox: DNS temporary failure. No market data fabricated. Public historical data documentation: https://github.com/binance/binance-public-data ; review terms before downloading/retention.
- No cloud deployment, Codex job or persistent collector started; no cost or actual orders.

## M1 acceptance
1. Acquire a permitted real historical BTC sample with source/date/timezone/checksum; schema, missing bars and timestamp units verified.
2. Validate public orderbook and trade read-only connectivity; report latency/gaps and failure explicitly.
3. Execute baseline on chronological untouched holdout after frozen rules and fees/slippage; publish data coverage, sample count, returns, drawdown and benchmark. Reject if insufficient data or negative evidence.
4. Validate macro feeds and point-in-time timestamps.
5. Run Kronos only if zero-cost compute and clean holdout are verified.
6. All outputs research only. No paid infrastructure or live trades without new explicit authorization.

Current execution blockers: sandbox external DNS; GitHub connector exposes branch/file operations but not new repo or general workflow dispatch; Codex Cloud handoff unverified. No unapproved automation scheduled.
