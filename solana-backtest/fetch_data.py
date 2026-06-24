"""Fetch SOL/USD OHLC candles from Kraken's public REST API.

No API key required — this hits the public, unauthenticated endpoint.

IMPORTANT LIMITATION: Kraken's public OHLC endpoint returns at most ~720
candles per call. At 1-minute resolution that is only the last ~12 hours,
which is NOT enough to backtest a strategy with 24h/48h lookbacks over a
meaningful period. Use this for a quick smoke test only.

For real backtesting, download Kraken's full historical OHLCVT dumps (free,
no key) and point backtest.py at the CSV. See README.md.

Usage:
    python fetch_data.py --pair SOLUSD --interval 1 --out data/SOLUSD_1_recent.csv
"""
import argparse
import os
import sys
import time

import requests

KRAKEN_OHLC_URL = "https://api.kraken.com/0/public/OHLC"


def fetch_ohlc(pair: str, interval: int, since: int | None = None) -> list[list]:
    params = {"pair": pair, "interval": interval}
    if since is not None:
        params["since"] = since
    resp = requests.get(KRAKEN_OHLC_URL, params=params, timeout=30)
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("error"):
        raise RuntimeError(f"Kraken API error: {payload['error']}")
    result = payload["result"]
    # The result dict has the candle list under the resolved pair name, plus
    # a "last" cursor key. Grab the first non-"last" key.
    key = next(k for k in result if k != "last")
    return result[key]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pair", default="SOLUSD", help="Kraken pair, e.g. SOLUSD")
    ap.add_argument("--interval", type=int, default=1,
                    help="Candle size in minutes (1, 5, 15, 60, 240, 1440, ...)")
    ap.add_argument("--out", default="data/SOLUSD_1_recent.csv")
    args = ap.parse_args()

    print(f"Fetching {args.pair} @ {args.interval}m from Kraken public API...")
    candles = fetch_ohlc(args.pair, args.interval)
    print(f"Got {len(candles)} candles "
          f"(public endpoint caps at ~720 — use the CSV dumps for history).")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        f.write("time,open,high,low,close,volume,trades\n")
        for c in candles:
            ts, o, h, l, cl, vwap, vol, count = c
            f.write(f"{ts},{o},{h},{l},{cl},{vol},{count}\n")

    first = time.strftime("%Y-%m-%d %H:%M", time.gmtime(candles[0][0]))
    last = time.strftime("%Y-%m-%d %H:%M", time.gmtime(candles[-1][0]))
    print(f"Wrote {args.out}  ({first} -> {last} UTC)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
