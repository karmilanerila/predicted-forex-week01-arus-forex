# Arus Forex Week

Live paper-trading forex bot for make.fun `predicted-forex-week-01`
(predicted.gg, five forex trading days, MPPM gamma=10).

Diversified major pairs (EUR-USD, GBP-USD, AUD-USD, USD-CAD, USD-CHF,
USD-JPY, EUR-GBP, EUR-JPY), signal blending 1d/3d/5d trend with a small
mean-reversion term, gross cap ~3x equity, per-pair cap 0.75x, intraday
drawdown guard (flatten + halt at -1% split P&L) and gain lock (cut to
25% after +1.2% split P&L) to protect each daily split under gamma=10.

Run: `CT_API_KEY=... RACE_COMMIT8=<commit8> python3 python/bot.py`
Paper trading only; no real funds.
