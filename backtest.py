"""历史回测：用 OKX BTC-USDT 1H 历史数据检验策略的胜率、盈亏比、最大回撤。

用法: python backtest.py [bars]   (默认 4000 根 1H K 线 ≈ 166 天)
依赖: requests pandas （同 requirements.txt）
"""
import sys
import time
import requests
import pandas as pd

import btc_monitor as S  # 复用同一套指标与参数，保证回测与实盘一致


def fetch_history(inst_id, bar, total=4000):
    """分页拉取历史 K 线（OKX history-candles，每页最多 100 根）。"""
    url = "https://www.okx.com/api/v5/market/history-candles"
    rows = []
    after = None
    cols = ["ts", "o", "h", "l", "c", "vol", "volCcy", "volCcyQuote", "confirm"]
    while len(rows) < total:
        params = {"instId": inst_id, "bar": bar, "limit": "100"}
        if after:
            params["after"] = after
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != "0":
            raise ValueError(f"OKX API 返回异常: {data}")
        batch = data["data"]
        if not batch:
            break
        rows.extend(batch)
        after = batch[-1][0]
        time.sleep(0.15)
    df = pd.DataFrame(rows[:total], columns=cols)
    df = df.iloc[::-1].reset_index(drop=True)
    for col in ["o", "h", "l", "c", "vol"]:
        df[col] = df[col].astype(float)
    df["ts"] = df["ts"].astype("int64")
    return df


def run_backtest(df):
    df = S.add_indicators(df.copy())
    closed = df[df["confirm"] == "1"].reset_index(drop=True)

    trades = []
    in_pos = False
    entry_price = entry_idx = None

    for i in range(1, len(closed)):
        prev, curr = closed.iloc[i - 1], closed.iloc[i]
        golden = prev["ema_fast"] <= prev["ema_slow"] and curr["ema_fast"] > curr["ema_slow"]
        death = prev["ema_fast"] >= prev["ema_slow"] and curr["ema_fast"] < curr["ema_slow"]
        vol_ratio = curr["vol"] / curr["vol_ma"] if curr["vol_ma"] > 0 else 0

        if not in_pos and golden and curr["c"] > curr["ema_trend"] and vol_ratio >= S.VOL_RATIO_THRESHOLD and curr["rsi"] < 70:
            in_pos = True
            entry_price = curr["c"]
            entry_idx = i
        elif in_pos and death:
            ret = curr["c"] / entry_price - 1
            trades.append({"entry_i": entry_idx, "exit_i": i, "ret": ret, "hours": i - entry_idx})
            in_pos = False

    if in_pos:  # 最后一笔未平仓，按最后收盘价计
        last = closed.iloc[-1]["c"]
        trades.append({"entry_i": entry_idx, "exit_i": len(closed) - 1, "ret": last / entry_price - 1,
                       "hours": len(closed) - 1 - entry_idx})

    return trades, closed


def report(trades, closed):
    n = len(trades)
    start_price, end_price = closed.iloc[0]["c"], closed.iloc[-1]["c"]
    bh = end_price / start_price - 1
    first_ts = pd.to_datetime(int(closed.iloc[0]["ts"]), unit="ms")
    last_ts = pd.to_datetime(int(closed.iloc[-1]["ts"]), unit="ms")
    print(f"\n===== 回测区间: {first_ts:%Y-%m-%d} ~ {last_ts:%Y-%m-%d} ({len(closed)} 根 1H K线) =====")
    print(f"买入持有收益: {bh * 100:+.2f}%")
    if n == 0:
        print("区间内没有触发任何交易。")
        return
    rets = [t["ret"] for t in trades]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for r in rets:
        equity *= 1 + r
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    print(f"交易次数: {n}")
    print(f"胜率: {len(wins) / n * 100:.1f}% ({len(wins)} 胜 / {len(losses)} 负)")
    print(f"平均单笔收益: {sum(rets) / n * 100:+.2f}% | 平均盈利: {sum(wins) / len(wins) * 100 if wins else 0:+.2f}% | 平均亏损: {sum(losses) / len(losses) * 100 if losses else 0:+.2f}%")
    print(f"盈亏比(总盈利/总亏损): {gross_win / gross_loss:.2f}" if gross_loss > 0 else "盈亏比: 无亏损交易")
    print(f"策略累计收益(满仓复利): {(equity - 1) * 100:+.2f}% | 最大回撤: {max_dd * 100:.2f}%")
    print(f"平均持仓时间: {sum(t['hours'] for t in trades) / n:.1f} 小时")
    print("\n逐笔明细:")
    for k, t in enumerate(trades, 1):
        et = pd.to_datetime(int(closed.iloc[t["entry_i"]]["ts"]), unit="ms")
        print(f"  #{k} 入场 {et:%m-%d %H:%M} 持有 {t['hours']:>3}h 收益 {t['ret'] * 100:+6.2f}%")


if __name__ == "__main__":
    bars = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    print(f"正在拉取 {bars} 根 {S.INST_ID} {S.BAR} 历史 K 线...")
    hist = fetch_history(S.INST_ID, S.BAR, bars)
    trades, closed = run_backtest(hist)
    report(trades, closed)
