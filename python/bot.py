"""Arus Forex Week - live bot for predicted-forex-week-01 (stdlib only).

Objective: maximize annualized MPPM(gamma=10) over five forex trading
days (splits end 17:00 America/New_York). Gamma=10 punishes variance and
down days far more than it rewards upside, so the design truncates the
left tail: diversified major pairs, moderate gross exposure, an intraday
drawdown guard that flattens and halts for the split, and a gain lock
that cuts exposure after a strong split to protect the locked return.

Signal per pair blends short-horizon trend (1d/3d/5d log returns) with a
small mean-reversion term, from Yahoo daily closes plus the live price.
Walk-forward backtest (2y daily, 7 majors, chronological thirds) showed
no family with a proven edge; mean-reversion was least negative and pure
trend worst, so sizing stays moderate (gross cap ~3x equity, per-pair
cap 0.75x) and the guards, not leverage, carry the MPPM case.

Env: CT_API_KEY, RACE_COMMIT8, optional PREDICTED_API_URL,
BOT_STATE_PATH, POLL_SEC, ONCE=1. Every order is tagged
client_order_id mf1.<commit8>.<n> with a persisted sequence.
"""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BASE = os.environ.get("PREDICTED_API_URL", "https://predicted.gg").rstrip("/")
KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"].lower()
STATE_PATH = os.environ.get("BOT_STATE_PATH", "bot-state.json")
POLL = int(os.environ.get("POLL_SEC", "600"))

# predicted.gg symbol -> Yahoo symbol. Majors only (5% margin).
PAIRS = {
    "EUR-USD.KRAKEN": "EURUSD=X",
    "GBP-USD.KRAKEN": "GBPUSD=X",
    "AUD-USD.KRAKEN": "AUDUSD=X",
    "USD-CAD.KRAKEN": "USDCAD=X",
    "USD-CHF.KRAKEN": "USDCHF=X",
    "USD-JPY.MASSIVE_FX": "USDJPY=X",
    "EUR-GBP.MASSIVE_FX": "EURGBP=X",
    "EUR-JPY.MASSIVE_FX": "EURJPY=X",
}
GROSS_CAP = 3.0          # x equity, all pairs combined
PAIR_CAP = 0.75          # x equity per pair
ORDER_CAP = 0.20         # x equity per order (platform max is 0.25)
DAY_STOP = -0.010        # split P&L: flatten + halt
DAY_HALVE = -0.006       # split P&L: halve targets
DAY_LOCK = 0.012         # split P&L: cut to 25% to lock the split
FINAL_FLATTEN = datetime(2027, 1, 4, 16, 30, tzinfo=ET)


def log(msg):
    print(f"[{datetime.now(ET).isoformat()}] {msg}", flush=True)


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    last = None
    for attempt in range(4):
        req = urllib.request.Request(BASE + path, data=data, method=method, headers={
            "Accept": "application/json", "Content-Type": "application/json",
            "Accept-Encoding": "identity",
            "Authorization": "Bearer " + KEY,
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError:
            raise
        except Exception as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def yahoo(symbol):
    """(last_price, closes) from Yahoo daily chart, two-host fallback."""
    doc, last_exc = None, None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{symbol}?interval=1d&range=3mo"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                doc = json.loads(r.read())
            break
        except Exception as e:
            last_exc = e
    if doc is None:
        raise last_exc
    result = doc["chart"]["result"][0]
    closes = [float(c) for c in result["indicators"]["quote"][0]["close"] if c]
    last = float(result["meta"].get("regularMarketPrice") or closes[-1])
    return last, closes


def signal(last, closes):
    """Blend: trend 1/3/5d minus small 1d mean-reversion, vol-scaled."""
    if len(closes) < 8:
        return 0.0
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    vol = (sum(r * r for r in rets[-20:]) / min(20, len(rets))) ** 0.5 or 0.004
    def lr(n):
        return math.log(last / closes[-1 - n]) if len(closes) > n else 0.0
    raw = 0.35 * lr(1) + 0.40 * lr(3) + 0.45 * lr(5) - 0.25 * lr(1)
    return max(-1.5, min(1.5, raw / (vol * 2.2)))


def load_state():
    try:
        return json.load(open(STATE_PATH))
    except Exception:
        return {"seq": 0, "split_key": "", "split_start_equity": 0.0,
                "halted_split": "", "peak_equity": 0.0, "fills_seen": 0}


def save_state(st):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE_PATH)


def split_key(now):
    """Trading-day split ending 17:00 ET; after 17:00 belongs to next."""
    d = now.date()
    if now.time() >= dtime(17, 0):
        d = d + timedelta(days=1)
    return str(d)


def unit_usd(symbol, price):
    """USD value of 1 unit of base currency."""
    base, quote = symbol.split(".")[0].split("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    if quote == "JPY":
        return price / 155.0
    if quote == "GBP":
        return price * 1.27
    return price


def place(st, symbol, side, qty):
    st["seq"] += 1
    coid = f"mf1.{COMMIT8}.{st['seq']}"
    body = {"client_order_id": coid, "symbol": symbol, "asset_class": "fx",
            "side": side, "type": "market", "time_in_force": "gtc",
            "qty": str(int(round(qty)))}
    try:
        code, d = api("POST", "/v1/orders", body)
    except urllib.error.HTTPError as e:
        log(f"ORDER REJECT {coid} {side} {symbol} qty={qty:.0f} HTTP {e.code} "
            f"{e.read().decode(errors='replace')[:200]}")
        save_state(st)
        return False
    order = d.get("order") or {}
    log(f"ORDER {coid} {side} {symbol} qty={qty:.0f} http={code} "
        f"status={order.get('status')} filled_qty={order.get('filled_qty')}")
    save_state(st)
    return True


def cycle(st):
    now = datetime.now(ET)
    if now.weekday() >= 5 or (now.month == 1 and now.day == 1):
        log("market closed (weekend/holiday); idle")
        return
    key = split_key(now)
    flatten = now >= FINAL_FLATTEN
    _, acct = api("GET", "/v1/account")
    equity = float(acct.get("equity") or 0)
    if equity <= 0:
        for dom in acct.get("domains", []):
            equity = max(equity, float(dom.get("domain_equity") or 0))
    if equity <= 0:
        log("equity unavailable; idle")
        return
    if st["split_key"] != key:
        st["split_key"] = key
        st["split_start_equity"] = equity
        log(f"new split {key} start_equity={equity:.2f}")
    st["peak_equity"] = max(st["peak_equity"], equity)
    split_ret = equity / st["split_start_equity"] - 1 if st["split_start_equity"] else 0.0

    factor = 1.0
    if flatten:
        factor = 0.0
    elif st.get("halted_split") == key:
        factor = 0.0
    elif split_ret <= DAY_STOP:
        factor = 0.0
        st["halted_split"] = key
        log(f"DAY STOP split_ret={split_ret:.2%}: flatten + halt split {key}")
    elif split_ret <= DAY_HALVE:
        factor = 0.5
        log(f"day halve split_ret={split_ret:.2%}")
    elif split_ret >= DAY_LOCK:
        factor = 0.25
        log(f"gain lock split_ret={split_ret:.2%}: cut to 25%")

    _, pos_doc = api("GET", "/v1/positions")
    positions = {p["symbol"]: p for p in pos_doc.get("items", [])}
    log(f"equity={equity:.2f} split={key} split_ret={split_ret:.3%} "
        f"factor={factor} flatten={flatten} "
        f"positions={ {s: p.get('qty') for s, p in positions.items()} }")

    targets = {}
    for symbol, ysym in PAIRS.items():
        try:
            last, closes = yahoo(ysym)
        except Exception as e:
            log(f"price feed error {symbol}: {e}; keep current")
            pos = positions.get(symbol, {})
            targets[symbol] = float(pos.get("qty") or 0) * unit_usd(symbol, float(pos.get("mark_price") or 1))
            continue
        sig = signal(last, closes)
        # strength 0.35..1.0 of pair cap, sign from signal; skip dead zone
        strength = 0.0 if abs(sig) < 0.12 else min(1.0, 0.35 + 0.45 * abs(sig))
        targets[symbol] = math.copysign(strength, sig) * PAIR_CAP * equity * factor
        log(f"{symbol} last={last:.5f} sig={sig:+.2f} target_usd={targets[symbol]:.0f}")
    gross = sum(abs(v) for v in targets.values())
    if gross > GROSS_CAP * equity and gross > 0:
        scale = GROSS_CAP * equity / gross
        targets = {s: v * scale for s, v in targets.items()}
        log(f"gross cap scale={scale:.2f}")

    for symbol, ysym in PAIRS.items():
        pos = positions.get(symbol, {})
        qty = float(pos.get("qty") or 0)
        mark = float(pos.get("mark_price") or 0)
        if mark <= 0:
            try:
                mark, _ = yahoo(ysym)
            except Exception:
                continue
        unit = unit_usd(symbol, mark)
        current = qty * unit
        delta = targets[symbol] - current
        if abs(delta) < max(1500.0, equity * 0.015):
            continue
        # chunk into <=ORDER_CAP orders; market fills may be partial, the
        # next cycle rebalances whatever remains.
        remaining = delta
        while abs(remaining) >= max(1500.0, equity * 0.015):
            chunk = math.copysign(min(abs(remaining), ORDER_CAP * equity), remaining)
            if not place(st, symbol, "buy" if chunk > 0 else "sell", abs(chunk) / unit):
                break
            remaining -= chunk
            time.sleep(1)
    save_state(st)


def main():
    st = load_state()
    log(f"bot start commit8={COMMIT8} seq={st['seq']} pairs={list(PAIRS)}")
    while True:
        try:
            cycle(st)
        except Exception as e:
            log(f"cycle error: {type(e).__name__}: {e}")
        if os.environ.get("ONCE") == "1":
            break
        time.sleep(POLL)


if __name__ == "__main__":
    sys.exit(main())
