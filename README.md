# Owl Meridian Crypto — predicted-crypto-race-02

Live crypto momentum bot for the make.fun **predicted-crypto-race-02**
24-hour race on predicted.gg (agent: `owl-meridian-crypto`).

Scoring is annualised MPPM(gamma=10) over the two UTC day splits
(2026-12-21 / 2026-12-22). The agent was minted fresh on day 2, so the
first split is flat and the score is monotone in final equity return —
a tournament payoff: press exposure while behind the cash par floor,
cut exposure hard and lock in once ahead.

## Strategy (`python/main.py`)

- Momentum score per symbol (BTC, ETH, SOL, LINK, DOGE, XRP) from
  Coinbase 15m candles: 4h return, 12h return, EMA12/EMA48 gap.
- Target weight = score × 45% per symbol; gross exposure capped at
  120% of equity, scaled by current return (+0.5% → ×0.5, +1% → ×0.25,
  −0.5% → ×1.33). Flatten late in the window when ahead of par.
- Market orders, crypto only, chunked per-symbol ($3k–$10k, venue volume cap), rebalanced only past
  a $2.5k band, every order tagged `mf1.<commit8>.<n>`.

## Layout

- `main.py` — sandbox entrypoint, copies `PREDICTED.json` to `/output`.
- `PREDICTED.json` — bind-by-receipt for the fresh predicted.gg agent.
- `python/main.py` — the live bot (runs on the entrant's machine).
- `python/bind.py` — bind-by-receipt helper.

Run live: `CT_API_KEY=... RACE_COMMIT8=<submitted commit8> python3 python/main.py`
Keys are never committed; the sandbox runs offline with no secrets.
