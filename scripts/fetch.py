"""Fetch market data and build docs/data.json for the FundFlow morning dashboard.

Runs daily in GitHub Actions (06:00 Asia/Bangkok = 23:00 UTC).
Ranks asset groups by 1-week relative return plus volume pressure.
"""
import json
import math
import datetime as dt
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

OUT = Path(__file__).resolve().parent.parent / "docs" / "data.json"

# group, name, yahoo ticker, tradingview symbol
ASSETS = [
    ("Stocks", "SET Index", "^SET.BK|^SET|TDEX.BK", "SET:SET"),
    ("Stocks", "S&P 500", "^GSPC", "SP:SPX"),
    ("Stocks", "Nasdaq 100", "^NDX", "NASDAQ:NDX"),
    ("Stocks", "SPY ETF", "SPY", "AMEX:SPY"),
    ("Crypto", "Bitcoin", "BTC-USD", "BITSTAMP:BTCUSD"),
    ("Crypto", "Ethereum", "ETH-USD", "BITSTAMP:ETHUSD"),
    ("Crypto", "IBIT (BTC ETF)", "IBIT", "NASDAQ:IBIT"),
    ("Oil", "WTI Crude", "CL=F", "NYMEX:CL1!"),
    ("Oil", "Brent Crude", "BZ=F", "NYMEX:BB1!"),
    ("Oil", "USO ETF", "USO", "AMEX:USO"),
    ("Gold", "Gold Futures", "GC=F", "COMEX:GC1!"),
    ("Gold", "GLD ETF", "GLD", "AMEX:GLD"),
    ("Bonds", "TLT (20Y+ Treasury)", "TLT", "NASDAQ:TLT"),
    ("Bonds", "IEF (7-10Y Treasury)", "IEF", "NASDAQ:IEF"),
    ("Dollar", "US Dollar Index", "DX-Y.NYB", "TVC:DXY"),
]

YIELDS = [("US 2Y", "^IRX", "DGS2"), ("US 10Y", "^TNX", "DGS10")]


def safe(x, nd=2):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), nd)


def atr(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().iloc[-1]


def asset_stats(tickers):
    """Try each '|'-separated Yahoo ticker until one returns enough history."""
    df = None
    for t in tickers.split("|"):
        try:
            df = yf.Ticker(t).history(period="6mo", interval="1d", auto_adjust=False)
            df = df.dropna(subset=["Close"])
        except Exception:
            df = None
        if df is not None and len(df) >= 30:
            break
    if df is None or len(df) < 30:
        raise ValueError(f"not enough data from {tickers}")
    c = df["Close"]
    last = c.iloc[-1]
    # 1-week return: last close vs close ~7 calendar days earlier
    week_ago = df.index[-1] - pd.Timedelta(days=7)
    prev = c[c.index <= week_ago]
    ret_1w = (last / prev.iloc[-1] - 1) * 100 if len(prev) else None
    vol = df["Volume"].replace(0, pd.NA).dropna()
    vol_ratio = None
    if len(vol) >= 25:
        vol_ratio = float(vol.iloc[-5:].mean() / vol.iloc[-25:-5].mean())
    sma20, sma50 = c.rolling(20).mean().iloc[-1], c.rolling(50).mean().iloc[-1]
    last5 = df.iloc[-5:]
    a = atr(df)
    trend = "up" if last > sma20 > sma50 else "down" if last < sma20 < sma50 else "mixed"
    return {
        "last": safe(last, 4),
        "ret_1w": safe(ret_1w),
        "vol_ratio": safe(vol_ratio),
        "sma20": safe(sma20, 4),
        "sma50": safe(sma50, 4),
        "trend": trend,
        "week_high": safe(last5["High"].max(), 4),
        "week_low": safe(last5["Low"].min(), 4),
        "high_20d": safe(df["High"].iloc[-20:].max(), 4),
        "low_20d": safe(df["Low"].iloc[-20:].min(), 4),
        "atr14": safe(a, 4),
        "spark": [safe(v, 4) for v in c.iloc[-30:].tolist()],
        "as_of": df.index[-1].strftime("%Y-%m-%d"),
    }


def fred_series(sid):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
    df = pd.read_csv(url)
    df.columns = ["date", "value"]
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df.dropna()
    df["date"] = pd.to_datetime(df["date"])
    return df


def yield_stats(name, sid):
    df = fred_series(sid)
    last = df.iloc[-1]
    prev = df[df["date"] <= last["date"] - pd.Timedelta(days=7)].iloc[-1]
    return {
        "name": name,
        "last": safe(last["value"], 3),
        "chg_1w_bp": safe((last["value"] - prev["value"]) * 100, 1),
        "as_of": last["date"].strftime("%Y-%m-%d"),
    }


def stablecoins():
    r = requests.get("https://stablecoins.llama.fi/stablecoincharts/all", timeout=30)
    r.raise_for_status()
    rows = r.json()
    def total(row):
        return float(row["totalCirculatingUSD"].get("peggedUSD", 0))
    last, prev = rows[-1], rows[-8]
    return {
        "total_usd_bn": safe(total(last) / 1e9, 1),
        "chg_1w_usd_bn": safe((total(last) - total(prev)) / 1e9, 2),
    }


def plan(a):
    """Draft trade idea from trend + weekly flow. Not financial advice."""
    s = a["stats"]
    if not s or s["atr14"] is None:
        return None
    last, atrv = s["last"], s["atr14"]
    flow_in = (s["ret_1w"] or 0) > 0 and (s["vol_ratio"] or 1) >= 1
    if s["trend"] == "up" and flow_in:
        bias = "Long"
        entry = max(s["sma20"], s["week_low"])
        stop = entry - 1.5 * atrv
        target = max(s["high_20d"], entry + 3 * atrv)
        note = "Uptrend with inflow: buy pullback toward SMA20 / weekly low."
    elif s["trend"] == "down" and not flow_in:
        bias = "Short / Avoid"
        entry = min(s["sma20"], s["week_high"])
        stop = entry + 1.5 * atrv
        target = min(s["low_20d"], entry - 3 * atrv)
        note = "Downtrend with outflow: sell rallies toward SMA20 / weekly high, or stay out."
    else:
        bias = "Wait"
        entry, stop, target = None, None, None
        note = f"Mixed signals. Watch breakout above {s['week_high']} or breakdown below {s['week_low']}."
    rr = None
    if entry and stop and target and entry != stop:
        rr = abs(target - entry) / abs(entry - stop)
    return {"bias": bias, "entry": safe(entry, 4), "stop": safe(stop, 4),
            "target": safe(target, 4), "rr": safe(rr, 2), "note": note}


def main():
    assets, errors = [], []
    for group, name, yt, tv in ASSETS:
        try:
            st = asset_stats(yt)
        except Exception as e:  # keep going if one source fails
            st, _ = None, errors.append(f"{name}: {e}")
        a = {"group": group, "name": name, "ticker": yt, "tv": tv, "stats": st}
        a["plan"] = plan(a)
        assets.append(a)

    yields = []
    for name, _, sid in YIELDS:
        try:
            yields.append(yield_stats(name, sid))
        except Exception as e:
            errors.append(f"{name}: {e}")

    try:
        stable = stablecoins()
    except Exception as e:
        stable, _ = None, errors.append(f"Stablecoins: {e}")

    # Flow score per asset: weekly return + volume pressure, z-scored across assets
    rets = [a["stats"]["ret_1w"] for a in assets if a["stats"] and a["stats"]["ret_1w"] is not None]
    mu = sum(rets) / len(rets) if rets else 0
    sd = (sum((r - mu) ** 2 for r in rets) / len(rets)) ** 0.5 if rets else 1
    for a in assets:
        s = a["stats"]
        if not s or s["ret_1w"] is None:
            a["score"] = None
            continue
        # Scale by cross-asset volatility but keep the sign: negative return = outflow
        z = s["ret_1w"] / (sd or 1)
        vr = s["vol_ratio"] or 1.0
        a["score"] = safe(z * (1 + 0.5 * (vr - 1)) if z > 0 else z * (1 + 0.5 * max(vr - 1, 0)), 2)

    groups = {}
    for a in assets:
        if a["score"] is not None:
            groups.setdefault(a["group"], []).append(a["score"])
    group_rank = sorted(
        [{"group": g, "score": safe(sum(v) / len(v), 2)} for g, v in groups.items()],
        key=lambda x: x["score"], reverse=True)

    # Risk-on/off: stocks+crypto vs gold+bonds+dollar
    gs = {g["group"]: g["score"] for g in group_rank}
    risk = (gs.get("Stocks", 0) + gs.get("Crypto", 0)) / 2 - (gs.get("Gold", 0) + gs.get("Bonds", 0) + gs.get("Dollar", 0)) / 3
    regime = "Risk-on" if risk > 0.3 else "Risk-off" if risk < -0.3 else "Neutral"

    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=7)))
    out = {
        "generated_bkk": now.strftime("%Y-%m-%d %H:%M"),
        "regime": regime, "risk_score": safe(risk, 2),
        "group_rank": group_rank, "assets": assets,
        "yields": yields, "stablecoins": stable, "errors": errors,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"Wrote {OUT} | regime={regime} | errors={len(errors)}")


if __name__ == "__main__":
    main()
