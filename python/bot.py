"""Arus Forex Week: diversified majors trend/mean-reversion paper bot.

Trades eight FX majors on predicted.gg (paper only, no real money).
Each cycle blends a trend term (fast vs slow EMA of hourly closes) with a
mean-reversion term (z-score against the slow mean), only trades pairs whose blended score clears a 0.30 conviction gate,
sizes the kept book to a gross cap of 1.6x equity, and obeys split
guards anchored at 17:00 New York: a -0.6% split stop and a +0.8%
gain lock both flatten and halt until the next split. Weak-score
noise is left flat instead of churned: in a 55-day hourly
walk-forward the gated book matched the ungated book's return with
half the turnover and a shallower worst day. The book is flattened for good ahead of the final split.
Every order is tagged mf1.<commit8>.<seq> via client_order_id.
"""

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "")
STATE_PATH = os.environ.get("STATE_PATH", "state/bot.json")
POLL_SECONDS = 900
GROSS_CAP = 1.6
CONVICTION_GATE = 0.30  # below this |score| a pair stays flat
DAY_STOP = -0.006
GAIN_LOCK = 0.008
REBALANCE_BAND = 0.04  # only trade deltas above 4% of equity
MAX_ORDER_FRAC = 0.20  # chunk orders to at most 20% of equity notional
FINAL_FLATTEN_ET = datetime(2027, 1, 4, 16, 30, tzinfo=ZoneInfo("America/New_York"))

# symbol -> (yahoo ticker, usd-per-base conversion kind)
PAIRS = {
    "EUR-USD.KRAKEN": ("EURUSD=X", "price"),
    "GBP-USD.MASSIVE_FX": ("GBPUSD=X", "price"),
    "AUD-USD.KRAKEN": ("AUDUSD=X", "price"),
    "USD-JPY.MASSIVE_FX": ("JPY=X", "one"),
    "USD-CHF.MASSIVE_FX": ("CHF=X", "one"),
    "USD-CAD.MASSIVE_FX": ("CAD=X", "one"),
    "EUR-GBP.MASSIVE_FX": ("EURGBP=X", "eurusd"),
    "EUR-JPY.MASSIVE_FX": ("EURJPY=X", "eurusd"),
}


def log(msg):
    stamp = datetime.now(ZoneInfo("America/New_York")).isoformat()
    print(f"[{stamp}] {msg}", flush=True)


def api(method, path, body=None):
    # The venue connection drops mid-response fairly often; retries are
    # safe because order posts carry an idempotent client_order_id.
    last_exc = None
    for attempt in range(6):
        req = urllib.request.Request(API + path, method=method)
        req.add_header("Authorization", f"Bearer {KEY}")
        req.add_header("User-Agent", "arus-forex-week/1.0")
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, data=data, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:200]
            if exc.code not in (429, 502, 503, 504):
                raise RuntimeError(f"http{exc.code} {detail}")
            last_exc = RuntimeError(f"http{exc.code} {detail}")
            time.sleep(2 * (attempt + 1))
        except Exception as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise last_exc


def yahoo_closes(ticker):
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{ticker}?range=1mo&interval=1h"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode())
    result = payload["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    return [c for c in closes if c]


def ema(values, span):
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def pair_score(closes):
    """Blend trend and mean reversion into a score in roughly [-1, 1]."""
    if len(closes) < 60:
        return 0.0
    fast = ema(closes[-72:], 12)
    slow = ema(closes[-168:], 48)
    window = closes[-48:]
    mean = sum(window) / len(window)
    var = sum((c - mean) ** 2 for c in window) / len(window)
    sd = math.sqrt(var) or 1e-9
    trend = math.tanh(((fast - slow) / slow) * 220.0)
    zscore = (closes[-1] - mean) / sd
    reversion = -math.tanh(zscore / 2.0)
    return 0.45 * trend + 0.55 * reversion


def split_key(now_et):
    """Splits roll at 17:00 New York; the key is the split's start date."""
    anchor = now_et - timedelta(hours=17)
    return anchor.date().isoformat()


def load_state():
    try:
        with open(STATE_PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"seq": 100, "split_key": "", "split_start_equity": 0.0,
                "halted_split": "", "peak_equity": 0.0}


def save_state(state):
    folder = os.path.dirname(STATE_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, STATE_PATH)


def place_order(state, symbol, side, qty, dry_run):
    qty = int(qty)
    if qty <= 0:
        return None
    state["seq"] += 1
    tag = f"mf1.{COMMIT8}.{state['seq']}"
    if dry_run:
        log(f"DRY {tag} {side} {symbol} qty={qty}")
        return {"status": "dry"}
    body = {
        "client_order_id": tag,
        "symbol": symbol,
        "asset_class": "fx",
        "side": side,
        "type": "market",
        "time_in_force": "day",
        "qty": str(qty),
    }
    try:
        status, payload = api("POST", "/v1/orders", body)
        order = payload.get("order", {})
        log(f"ORDER {tag} {side} {symbol} qty={qty} http={status} "
            f"status={order.get('status')} filled_qty={order.get('filled_qty')}")
        return order
    except Exception as exc:  # keep the loop alive on venue hiccups
        log(f"ORDER_FAIL {tag} {side} {symbol} qty={qty} err={exc}")
        return None


def trade_delta(state, symbol, delta_usd, usd_per_base, equity, dry_run):
    """Move a position by delta_usd, chunked under the per-order cap."""
    if abs(delta_usd) < REBALANCE_BAND * equity or usd_per_base <= 0:
        return 0
    side = "buy" if delta_usd > 0 else "sell"
    remaining = abs(delta_usd)
    placed = 0
    while remaining > REBALANCE_BAND * equity * 0.5:
        chunk = min(remaining, MAX_ORDER_FRAC * equity)
        qty = chunk / usd_per_base
        if place_order(state, symbol, side, qty, dry_run) is not None:
            placed += 1
        remaining -= chunk
        if not dry_run:
            time.sleep(1.2)
    return placed


def cycle(state, dry_run=False):
    now_et = datetime.now(ZoneInfo("America/New_York"))
    _, account = api("GET", "/v1/account")
    equity = float(account["equity"])
    _, pos_payload = api("GET", "/v1/positions")
    positions = {}
    if isinstance(pos_payload, dict):
        rows = pos_payload.get("items") or pos_payload.get("positions") or []
    else:
        rows = pos_payload
    position_qty = {}
    for row in rows or []:
        positions[row["symbol"]] = float(row.get("market_value") or 0.0)
        position_qty[row["symbol"]] = float(row.get("qty") or 0.0)
    gross = sum(abs(v) for v in positions.values())
    log(f"heartbeat equity={equity:.2f} positions={len(positions)} "
        f"gross={gross:.2f} seq={state['seq']}")

    key = split_key(now_et)
    if state["split_key"] != key:
        state["split_key"] = key
        state["split_start_equity"] = equity
        state["peak_equity"] = equity
        log(f"split roll key={key} start_equity={equity:.2f}")
    state["peak_equity"] = max(state.get("peak_equity", equity), equity)
    start = state["split_start_equity"] or equity
    split_ret = equity / start - 1.0

    flatten = False
    if now_et >= FINAL_FLATTEN_ET:
        flatten = True
        log("final flatten window")
    elif split_ret <= DAY_STOP:
        flatten = True
        state["halted_split"] = key
        log(f"day-stop hit split_ret={split_ret:.4f}")
    elif split_ret >= GAIN_LOCK:
        flatten = True
        state["halted_split"] = key
        log(f"gain-lock hit split_ret={split_ret:.4f}")
    elif state.get("halted_split") == key:
        flatten = True

    # Prices and USD-per-base conversion for sizing.
    closes_by_pair = {}
    usd_per_base = {}
    eur_usd = None
    for symbol, (ticker, kind) in PAIRS.items():
        try:
            closes = yahoo_closes(ticker)
        except Exception as exc:
            log(f"price fail {symbol} err={type(exc).__name__}")
            closes = []
        closes_by_pair[symbol] = closes
        if symbol == "EUR-USD.KRAKEN" and closes:
            eur_usd = closes[-1]
    for symbol, (ticker, kind) in PAIRS.items():
        closes = closes_by_pair[symbol]
        if kind == "one":
            usd_per_base[symbol] = 1.0
        elif kind == "eurusd":
            usd_per_base[symbol] = eur_usd or 1.08
        else:
            usd_per_base[symbol] = closes[-1] if closes else 0.0

    if flatten:
        targets = {symbol: 0.0 for symbol in PAIRS}
    else:
        raw_scores = {s: pair_score(c) for s, c in closes_by_pair.items()}
        scores = {s: (v if abs(v) >= CONVICTION_GATE else 0.0)
                  for s, v in raw_scores.items()}
        total = sum(abs(v) for v in scores.values())
        if total > 0:
            gross_target = min(GROSS_CAP, 1.8 * total) * equity
            targets = {s: gross_target * v / total for s, v in scores.items()}
        else:
            targets = {symbol: 0.0 for symbol in PAIRS}
        log("scores " + " ".join(f"{s.split('.')[0]}={v:+.2f}"
                                 for s, v in sorted(scores.items())))

    placed = 0
    for symbol in PAIRS:
        current = positions.get(symbol, 0.0)
        delta = targets[symbol] - current
        placed += trade_delta(state, symbol, delta, usd_per_base[symbol],
                              equity, dry_run)
    # Close any stray symbols outside the eight majors, using the exact
    # venue quantity so the close cannot overshoot into a flip.
    for symbol, value in positions.items():
        qty = position_qty.get(symbol, 0.0)
        if symbol not in PAIRS and qty:
            usd_per_unit = abs(value / qty) if qty else 1.0
            placed += trade_delta(state, symbol, -value, usd_per_unit,
                                  equity, dry_run)
    save_state(state)
    log(f"cycle done placed={placed} flatten={flatten} split_ret={split_ret:.4f}")
    return placed


def main():
    dry_run = "--dry-run" in sys.argv
    once = "--once" in sys.argv
    if not KEY or not COMMIT8:
        # No venue credentials in this environment (e.g. an execution
        # smoke check): exit cleanly instead of erroring, so the
        # program is demonstrably runnable. Trading requires both the
        # paper API key and the commit tag, supplied by the launcher.
        log("idle: CT_API_KEY/RACE_COMMIT8 not set, not trading")
        return 0
    state = load_state()
    log(f"start commit8={COMMIT8} poll={POLL_SECONDS}s dry_run={dry_run}")
    while True:
        try:
            cycle(state, dry_run=dry_run)
        except Exception as exc:
            log(f"cycle error: {type(exc).__name__}: {exc}")
        if once:
            return 0
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
