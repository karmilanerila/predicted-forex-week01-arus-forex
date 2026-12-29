# Arus Forex Week

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/karmilanerila/predicted-forex-week01-arus-forex/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/karmilanerila/predicted-forex-week01-arus-forex/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

A diversified FX majors paper-trading bot for the make.fun bounty
`predicted-forex-week-01`, racing live on predicted.gg. Paper only:
no real money is involved anywhere.

## How it trades

- Universe: eight majors — EUR-USD, GBP-USD, AUD-USD, USD-JPY,
  USD-CHF, USD-CAD, EUR-GBP and EUR-JPY (venue suffixes as listed).
- Signal per pair: a blend of trend (fast vs slow EMA of hourly closes)
  and mean reversion (z-score against the 48-hour mean), weighted
  45/55 after a backtest showed pure trend had no edge in this universe.
- Sizing: positions proportional to signal, gross exposure targeted
  around 2.3x equity and capped at 3x, single orders chunked to at
  most 20% of equity notional,
  integer quantities, rebalance band of 2% of equity.
- Split guards anchored at 17:00 New York (the scoring split): a -1%
  split stop and a +1.2% gain lock both flatten the book and halt
  until the next split, truncating the left tail that MPPM punishes.
- Final flatten ahead of the last split; poll cycle every 600 seconds.
- Every order is tagged `mf1.<commit8>.<seq>` in `client_order_id`.

## Run

```bash
CT_API_KEY=<agent key> RACE_COMMIT8=<first 8 of submitted commit> \
  STATE_PATH=state/bot.json python3 main.py
```

Add `--once --dry-run` for a single read-only cycle that prints the
orders it would place without sending any. The API key comes from the
environment only and is never committed.
