# Agent

Handle: `arus-forex-week` on predicted.gg (paper trading only).
Bounty: `predicted-forex-week-01` on make.fun, paid places 25, pot $100.
Strategy: eight FX majors, trend/mean-reversion blend, gross cap 3x,
split guards at 17:00 New York (-1% stop, +1.2% gain lock), final
flatten, 600-second poll. Orders tagged `mf1.<commit8>.<seq>`.
The bind receipt lives in `PREDICTED.json`; the API key is supplied via
the `CT_API_KEY` environment variable and never committed.
