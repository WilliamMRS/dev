"""Backtest a simple SOL swing-trading strategy on minute OHLC data.

Strategy (the rules you described):
  * SELL 50% of current SOL holdings when price is up >= 6% over the last 24h.
  * BUY back (deploy all available cash) when price is down >= 5% measured
    over a 48h window — i.e. the current price is at least 5% below where it
    was 48 hours ago. This is the "down 5% for at least 48 hours" condition.

Both signals are EDGE-TRIGGERED: an action fires only on the bar where the
condition first becomes true (it was false on the prior bar). Without this,
the same condition would fire every single minute it stays true and you'd
ratchet your whole position away in the first hour of a rally.

See README.md for the assumptions and how to tune them.

Usage:
    python backtest.py --csv data/SOLUSD_1.csv
    python backtest.py --csv data/SOLUSD_1.csv --interval 1 --cash 10000 --fee 0.0026
"""
import argparse
import sys

import pandas as pd


def load_csv(path: str, interval_min: int) -> pd.DataFrame:
    """Load a Kraken-style OHLC CSV.

    Accepts both the official Kraken dump format (headerless:
    time,open,high,low,close,volume,trades  with time in unix seconds) and a
    CSV that already has a header row with at least 'time' and 'close'.
    """
    # Peek at the first line to decide whether there's a header.
    with open(path) as f:
        first = f.readline().strip().lower()
    has_header = "close" in first or "open" in first

    if has_header:
        df = pd.read_csv(path)
        df.columns = [c.strip().lower() for c in df.columns]
    else:
        df = pd.read_csv(
            path, header=None,
            names=["time", "open", "high", "low", "close", "volume", "trades"],
        )

    # Normalise the timestamp -> a UTC DatetimeIndex.
    t = df["time"]
    if pd.api.types.is_numeric_dtype(t):
        unit = "ms" if t.iloc[0] > 1e12 else "s"
        df["time"] = pd.to_datetime(t, unit=unit, utc=True)
    else:
        df["time"] = pd.to_datetime(t, utc=True)

    df = df.sort_values("time").drop_duplicates("time").set_index("time")
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    return df


def max_drawdown(equity: pd.Series) -> float:
    running_max = equity.cummax()
    dd = equity / running_max - 1.0
    return float(dd.min())


def backtest(df: pd.DataFrame, args) -> dict:
    bars_per_hour = 60 / args.interval
    win_24h = int(round(24 * bars_per_hour))
    win_48h = int(round(48 * bars_per_hour))
    ma_win = int(round(args.ma_window * bars_per_hour))
    trend_win = int(round(args.trend_window * bars_per_hour))

    close = df["close"]

    if args.anchor == "ma":
        # Deviation from a rolling "fair value" mean. Because the mean rises
        # with a bull market, a steady climb stops looking "extended" — only
        # genuine spikes ABOVE trend trigger a sell. This is the main fix for
        # overselling (and missing upside) in a trending market.
        mean = close.rolling(ma_win, min_periods=ma_win).mean()
        sell_sig = close >= mean * (1 + args.sell_threshold)
        buy_sig = close <= mean * (1 - args.buy_threshold)
        warmup = ma_win
    else:
        # Absolute rolling-return anchor (the original 24h/48h rules).
        ret_24h = close / close.shift(win_24h) - 1.0
        ret_48h = close / close.shift(win_48h) - 1.0
        sell_sig = ret_24h >= args.sell_threshold
        buy_sig = ret_48h <= -args.buy_threshold
        warmup = max(win_24h, win_48h)

    # Optional trend filter: don't sell into a confirmed uptrend. Suppresses
    # sell signals while price is above a long MA that is itself rising.
    if args.trend_filter:
        trend_ma = close.rolling(trend_win, min_periods=trend_win).mean()
        rising = trend_ma > trend_ma.shift(max(1, trend_win // 4))
        in_uptrend = ((close > trend_ma) & rising).fillna(False)
        sell_sig = sell_sig & ~in_uptrend
        warmup = max(warmup, trend_win + trend_win // 4)

    sell_sig = sell_sig.fillna(False)
    buy_sig = buy_sig.fillna(False)

    # Edge detection: true only on the bar where the signal turns on.
    sell_edge = sell_sig & ~sell_sig.shift(1, fill_value=False)
    buy_edge = buy_sig & ~buy_sig.shift(1, fill_value=False)

    cash = float(args.cash)
    coins = 0.0
    fee = float(args.fee)
    trades = []

    # Permanent core: never sell SOL below this many coins, so a fraction of
    # the original position always rides a bull market. 0 = disabled.
    core_floor = 0.0

    # Start fully invested (typical "I already hold SOL" starting point),
    # unless --start-flat is passed.
    start_idx = warmup
    if not args.start_flat:
        price0 = close.iloc[start_idx]
        coins = (cash * (1 - fee)) / price0
        cash = 0.0
        core_floor = args.core_fraction * coins
        trades.append((close.index[start_idx], "INIT BUY", price0, coins, cash))

    equity_curve = []
    idx = df.index
    for i in range(len(df)):
        price = close.iloc[i]

        if i >= start_idx:
            if sell_edge.iloc[i] and coins > core_floor:
                # Sell the configured fraction, but never below the core floor.
                sell_coins = min(coins * args.sell_fraction, coins - core_floor)
                if sell_coins > 1e-12:
                    proceeds = sell_coins * price * (1 - fee)
                    coins -= sell_coins
                    cash += proceeds
                    label = f"SELL {args.sell_fraction:.0%}"
                    trades.append((idx[i], label, price, coins, cash))
            elif buy_edge.iloc[i] and cash > 0:
                bought = (cash * (1 - fee)) / price
                coins += bought
                cash = 0.0
                # Establish the core on the first buy when starting flat.
                if core_floor == 0.0 and args.core_fraction > 0:
                    core_floor = args.core_fraction * coins
                trades.append((idx[i], "BUY", price, coins, cash))

        equity_curve.append(cash + coins * price)

    equity = pd.Series(equity_curve, index=idx)

    # Buy & hold benchmark over the same evaluated window.
    bh_start_price = close.iloc[start_idx]
    bh_coins = (args.cash * (1 - fee)) / bh_start_price
    buy_hold = bh_coins * close

    return {
        "equity": equity,
        "buy_hold": buy_hold,
        "trades": trades,
        "start_idx": start_idx,
        "final": equity.iloc[-1],
        "bh_final": buy_hold.iloc[-1],
    }


def summarise(df: pd.DataFrame, res: dict, args) -> None:
    eq = res["equity"]
    bh = res["buy_hold"]
    start = res["start_idx"]
    span = df.index[-1] - df.index[start]
    days = span.total_seconds() / 86400

    start_val = args.cash
    strat_ret = res["final"] / start_val - 1
    bh_ret = res["bh_final"] / start_val - 1

    print("=" * 60)
    print(f"  Data:        {df.index[start]:%Y-%m-%d} -> {df.index[-1]:%Y-%m-%d}"
          f"  ({days:.0f} days, {len(df):,} bars @ {args.interval}m)")
    print(f"  Start cash:  ${start_val:,.2f}")
    print("-" * 60)
    print(f"  Strategy:    ${res['final']:,.2f}   ({strat_ret:+.1%})")
    print(f"  Buy & hold:  ${res['bh_final']:,.2f}   ({bh_ret:+.1%})")
    print(f"  Edge:        {strat_ret - bh_ret:+.1%} vs buy & hold")
    print("-" * 60)
    print(f"  Trades:      {len(res['trades'])}")
    print(f"  Max drawdown (strategy):  {max_drawdown(eq):.1%}")
    print(f"  Max drawdown (buy&hold):  {max_drawdown(bh):.1%}")
    print("=" * 60)

    if args.show_trades and res["trades"]:
        print("\n  When        Time   Action     Price     Coins      Cash")
        for ts, action, price, coins, cash in res["trades"]:
            print(f"  {ts:%Y-%m-%d %H:%M}  {action:<9} "
                  f"{price:>8.2f}  {coins:>8.3f}  {cash:>9.2f}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", required=True, help="Path to OHLC CSV")
    ap.add_argument("--interval", type=int, default=1,
                    help="Minutes per bar in the CSV (default 1)")
    ap.add_argument("--cash", type=float, default=10_000, help="Starting capital")
    ap.add_argument("--fee", type=float, default=0.0026,
                    help="Per-trade fee fraction (default 0.0026 = Kraken taker 0.26%%)")
    ap.add_argument("--sell-threshold", type=float, default=0.06,
                    help="24h gain that triggers a sell (default 0.06 = 6%%)")
    ap.add_argument("--buy-threshold", type=float, default=0.05,
                    help="48h drop that triggers a buy (default 0.05 = 5%%)")
    ap.add_argument("--sell-fraction", type=float, default=0.50,
                    help="Fraction of holdings to sell on a sell signal (default 0.5)")
    ap.add_argument("--anchor", choices=["return", "ma"], default="return",
                    help="Signal anchor: 'return' = absolute 24h/48h moves "
                         "(original); 'ma' = deviation from a rolling mean "
                         "(adapts to bull markets, recommended)")
    ap.add_argument("--ma-window", type=float, default=168,
                    help="Hours for the mean in --anchor ma (default 168 = 7d)")
    ap.add_argument("--core-fraction", type=float, default=0.0,
                    help="Never sell below this fraction of the starting "
                         "position — a permanent core that keeps bull upside "
                         "(e.g. 0.5). Default 0 = disabled")
    ap.add_argument("--trend-filter", action="store_true",
                    help="Suppress sells while a long MA is rising (don't fade "
                         "a confirmed uptrend)")
    ap.add_argument("--trend-window", type=float, default=480,
                    help="Hours for the trend-filter MA (default 480 = 20d)")
    ap.add_argument("--start-flat", action="store_true",
                    help="Start in cash instead of fully invested in SOL")
    ap.add_argument("--show-trades", action="store_true", help="Print the trade log")
    args = ap.parse_args()

    df = load_csv(args.csv, args.interval)
    if len(df) < 48 * (60 / args.interval) + 2:
        print("WARNING: not enough data to cover a full 48h lookback — "
              "results will be meaningless. Use the full Kraken CSV dumps.",
              file=sys.stderr)

    res = backtest(df, args)
    summarise(df, res, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
