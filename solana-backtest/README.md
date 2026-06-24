# Solana swing-trade backtest

Backtests a simple SOL/USD swing strategy on minute-resolution OHLC data.

## The strategy

- **Sell** 50% of SOL holdings when price is up **≥ 6% over the last 24h**.
- **Buy** back (deploy all cash) when price is down **≥ 5% over a 48h window**
  — i.e. the current price is at least 5% below where it was 48 hours ago.

Both signals are **edge-triggered**: an action fires only on the bar where the
condition first becomes true, not every minute it stays true. Otherwise a
single rally would sell off your whole stack in minutes.

## Where to get the data

You asked about Kraken Pro / a read-only key. Here's the honest layout:

| Source | Key needed? | Minute history | Good for |
| --- | --- | --- | --- |
| **Kraken historical CSV dumps** | No | **Full history** | ✅ Backtesting — use this |
| Kraken public OHLC REST API | No | Last ~720 bars (~12h at 1m) | Quick smoke test only |
| Kraken Pro read-only API key | Yes | Same ~720-bar cap | Live balances/your trades, **not** more history |

**A read-only key does _not_ unlock more historical candles.** The public OHLC
endpoint is already keyless and capped at ~720 bars; a key only adds *private*
data (your balances, your fills). So for backtesting you don't need a key at all
— you need Kraken's downloadable dumps:

1. Go to Kraken's **"Downloadable historical market data (OHLCVT)"** page:
   <https://support.kraken.com/hc/en-us/articles/360047124832>
2. Download the quarterly OHLCVT archive and pull out **`SOLUSD_1.csv`**
   (1-minute bars; they also ship 5m, 15m, 60m, 1440m).
3. Drop it in `data/` and point the backtester at it.

Format is headerless: `time,open,high,low,close,volume,trades` with `time` in
unix seconds — `backtest.py` reads that directly.

When you're ready to go live/paper-trade, *that's* when the read-only key
matters (for reading balances) — backtesting doesn't.

## Setup

```bash
pip install -r requirements.txt
```

## Run

```bash
# Full backtest on the downloaded dump:
python backtest.py --csv data/SOLUSD_1.csv --show-trades

# Quick smoke test on ~12h of live data (proves the pipeline, not the edge):
python fetch_data.py --pair SOLUSD --interval 1 --out data/SOLUSD_1_recent.csv
python backtest.py --csv data/SOLUSD_1_recent.csv
```

Output compares the strategy against buy-and-hold, with trade count and max
drawdown for each.

## Tunable assumptions (flags)

| Flag | Default | Meaning |
| --- | --- | --- |
| `--sell-threshold` | 0.06 | 24h gain that triggers a sell |
| `--buy-threshold` | 0.05 | 48h drop that triggers a buy |
| `--sell-fraction` | 0.50 | how much of holdings to sell per signal |
| `--fee` | 0.0026 | per-trade fee (Kraken taker = 0.26%) |
| `--cash` | 10000 | starting capital |
| `--start-flat` | off | start in cash instead of holding SOL |

## Interpretation notes / things to refine

- **"Down 5% for at least 48 hours"** is implemented as *"price now is ≥5%
  below the price 48h ago."* An alternative reading is *"price has stayed below
  a -5% line continuously for 48h."* If you want that stricter version, say so
  and I'll add it.
- Trades execute at the **close** of the signal bar with no slippage modelled
  (fees are). Fine for minute bars; tighten if you go to second-level data.
- The strategy can sell repeatedly on stair-stepping rallies (each fresh 24h
  +6% edge), and only rebuys on a fresh 48h -5% edge. Watch the trade log to
  sanity-check that behaviour against your intent.
