"""Owl Meridian Crypto — live bot for predicted-crypto-race-02.

Objective: maximise annualised MPPM(gamma=10) over the two UTC splits.
With the first split flat (agent minted on day 2), MPPM is monotone in the
final equity return, so this is a tournament: be risk-seeking while behind
the par floor (a small loss and a large loss both pay nothing) and
risk-averse once ahead (lock the lead in). Concretely:

* Signal: per-symbol momentum score from Coinbase 15m candles
  (4h return, 12h return, EMA12/EMA48 gap), squashed with tanh.
* Sizing: target weight = score * 45% per symbol, gross capped at 120%
  of equity (160% when behind, scaled down hard when ahead).
* Profit lock: exposure multiplier 0.5 above +0.5% equity return,
  0.25 above +1.0%; flatten late in the window if ahead.
* Orders: market, crypto only, chunked to <= $12k, every order tagged
  mf1.<commit8>.<n> with a persisted monotone counter. Rebalance only
  when a symbol is > $2.5k away from target (fee/spread discipline).

Runs on the entrant's machine. Env: CT_API_KEY, RACE_COMMIT8,
optional STATE_FILE, POLL_INTERVAL_SEC, ONCE=1, DRY_RUN=1,
RACE_END_UTC (ISO, default 2026-12-22T21:15:00Z).
Never commit keys.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import http.client
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD", "LINK-USD", "DOGE-USD", "XRP-USD"]
MAX_PER_SYMBOL = 0.45
GROSS_CAP = 1.20
CHUNK_USD = 12_000.0
# Venue volume cap: an order is at most ~10% of the last minute's traded
# volume, so alt chunks must be far smaller than BTC chunks.
CHUNK_BY_SYMBOL = {"BTC-USD": 10_000.0, "ETH-USD": 5_000.0, "SOL-USD": 4_000.0,
                   "LINK-USD": 3_000.0, "DOGE-USD": 3_000.0, "XRP-USD": 3_000.0}
REBALANCE_BAND_USD = 2_500.0
START_EQUITY = 100_000.0


def http_json(url: str, key: str | None = None, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "User-Agent": "owl-meridian/1.0"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if payload is not None else "GET")
    last_exc = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise last_exc


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def momentum_score(closes: list[float]) -> float:
    """closes: 15m closes, oldest first. Returns score in [-1, 1]."""
    if len(closes) < 50:
        return 0.0
    last = closes[-1]
    ret_4h = last / closes[-17] - 1.0
    ret_12h = last / closes[-49] - 1.0
    gap = ema(closes, 12) / ema(closes, 48) - 1.0
    return (0.45 * math.tanh(ret_4h / 0.010)
            + 0.30 * math.tanh(ret_12h / 0.020)
            + 0.25 * math.tanh(gap / 0.004))


def exposure_multiplier(ret: float) -> float:
    """Tournament asymmetry: protect a lead, press when behind par."""
    if ret >= 0.010:
        return 0.25
    if ret >= 0.005:
        return 0.50
    if ret >= 0.0025:
        return 0.75
    if ret <= -0.005:
        return 1.33
    return 1.0


class Bot:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        assert len(self.commit8) == 8 and all(c in "0123456789abcdef" for c in self.commit8)
        self.state_path = os.environ.get(
            "STATE_FILE", os.path.expanduser("~/.owl-meridian-state.json"))
        self.dry = os.environ.get("DRY_RUN") == "1"
        self.race_end = datetime.fromisoformat(
            os.environ.get("RACE_END_UTC", "2026-12-22T21:15:00+00:00"))
        self.state = {"seq": 0, "peak_equity": START_EQUITY}
        if os.path.exists(self.state_path):
            try:
                self.state.update(json.load(open(self.state_path)))
            except (OSError, ValueError):
                pass

    def save_state(self) -> None:
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.state, fh)
        os.replace(tmp, self.state_path)

    def candles(self, symbol: str) -> list[float]:
        rows = http_json(
            f"https://api.exchange.coinbase.com/products/{symbol}/candles?granularity=900")
        rows = sorted(rows)
        return [float(r[4]) for r in rows]

    def place(self, symbol: str, side: str, qty: float) -> float:
        """Place one order; on a volume-cap refusal retry at the venue's
        stated max_qty. Returns the qty actually accepted (0 if refused)."""
        for _ in range(4):
            self.state["seq"] += 1
            cid = f"mf1.{self.commit8}.{self.state['seq']}"
            self.save_state()  # never reuse a client_order_id after a crash
            order = {"client_order_id": cid, "symbol": symbol,
                     "asset_class": "crypto", "side": side, "type": "market",
                     "qty": f"{qty:.8f}", "time_in_force": "gtc"}
            if self.dry:
                print(f"DRY {cid} {side} {qty:.8f} {symbol}", flush=True)
                return qty
            try:
                resp = http_json(f"{API}/v1/orders", self.key, order)
            except urllib.error.HTTPError as exc:
                body = exc.read().decode(errors="replace")
                print(f"{cid} refused HTTP {exc.code}: {body[:300]}", flush=True)
                try:
                    max_qty = float(json.loads(body)["details"]["max_qty"])
                except (ValueError, KeyError, TypeError):
                    return 0.0
                if max_qty <= 0 or max_qty >= qty:
                    return 0.0
                qty = max_qty * 0.95
                continue
            o = resp.get("order", {})
            print(f"{cid} {side} {qty:.8f} {symbol} status={o.get('status')} "
                  f"filled={o.get('filled_qty')}", flush=True)
            return qty
        return 0.0

    def tick(self) -> None:
        account = http_json(f"{API}/v1/account", self.key)
        equity = float(account["equity"])
        ret = equity / START_EQUITY - 1.0
        self.state["peak_equity"] = max(self.state["peak_equity"], equity)
        positions = {}
        for item in http_json(f"{API}/v1/positions", self.key).get("items", []):
            positions[item["symbol"]] = float(item.get("qty") or 0)
        now = datetime.now(timezone.utc)
        minutes_left = (self.race_end - now).total_seconds() / 60.0

        weights: dict[str, float] = {}
        prices: dict[str, float] = {}
        for symbol in SYMBOLS:
            closes = self.candles(symbol)
            prices[symbol] = closes[-1]
            weights[symbol] = momentum_score(closes) * MAX_PER_SYMBOL
        gross = sum(abs(w) for w in weights.values())
        cap = GROSS_CAP * exposure_multiplier(ret)
        if gross > cap:
            weights = {s: w * cap / gross for s, w in weights.items()}
        # Late-window lock: ahead of par, go flat and keep the score.
        if minutes_left < 45 and ret > 0.003:
            weights = {s: 0.0 for s in SYMBOLS}
        elif minutes_left < 10:
            weights = {s: 0.0 for s in SYMBOLS}

        print(f"[{now.isoformat()}] equity={equity:.2f} ret={ret*100:+.3f}% "
              f"cap={cap:.2f} weights=" +
              ",".join(f"{s.split('-')[0]}:{weights[s]*100:+.1f}%" for s in SYMBOLS),
              flush=True)
        for symbol in SYMBOLS:
            price = prices[symbol]
            delta = weights[symbol] * equity - positions.get(symbol, 0.0) * price
            while abs(delta) >= REBALANCE_BAND_USD:
                chunk = math.copysign(
                    min(abs(delta), CHUNK_BY_SYMBOL.get(symbol, CHUNK_USD)), delta)
                accepted = self.place(symbol, "buy" if chunk > 0 else "sell",
                                      abs(chunk) / price)
                if accepted <= 0:
                    break  # refused outright; retry next tick, don't spin
                delta -= math.copysign(accepted * price, delta)
                if not self.dry:
                    time.sleep(0.4)
        self.save_state()


def main() -> int:
    bot = Bot()
    poll = max(60, int(os.environ.get("POLL_INTERVAL_SEC", "300")))
    while True:
        try:
            bot.tick()
        except (urllib.error.URLError, http.client.HTTPException, OSError, KeyError, ValueError) as exc:
            print(f"tick error: {exc}", file=sys.stderr, flush=True)
        if os.environ.get("ONCE") == "1":
            return 0
        if datetime.now(timezone.utc) > bot.race_end:
            print("race window over, exiting", flush=True)
            return 0
        time.sleep(poll)


if __name__ == "__main__":
    raise SystemExit(main())
