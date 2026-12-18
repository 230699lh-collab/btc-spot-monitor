import os
import json
import requests
import pandas as pd
from datetime import datetime, timezone

# ================= 1. 基础配置 =================
INST_ID = "BTC-USDT"       # 监控交易对
BAR = "1H"                 # 1 小时周期

# 从 GitHub Secrets / 环境变量中安全读取
FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# 策略参数
EMA_FAST = 7
EMA_SLOW = 25
EMA_TREND = 200            # 大趋势过滤均线（1H 级别）
RSI_PERIOD = 14
VOL_MA_PERIOD = 20
VOL_RATIO_THRESHOLD = 1.2  # 放量阈值：当前成交量需 >= 均量的 1.2 倍
ATR_PERIOD = 14            # 波动率（用于止损止盈参考）
ATR_STOP_MULT = 1.5        # 止损 = 收盘价 - 1.5 * ATR
ATR_TARGET_MULT = 3.0      # 目标 = 收盘价 + 3.0 * ATR（盈亏比 2:1）
REQUIRE_DAILY_UPTREND = True   # 做多信号额外要求：日线收盘价 > 日线 EMA200（多周期共振）
STATE_FILE = os.getenv("STATE_FILE", "state.json")  # 记录上次检查到哪根 K 线，防止漏信号/重复提醒


def fetch_okx_candles(inst_id, bar, limit=300):
    url = "https://www.okx.com/api/v5/market/candles"
    params = {"instId": inst_id, "bar": bar, "limit": str(limit)}
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "0":
        raise ValueError(f"OKX API 返回异常: {data}")

    columns = ["ts", "o", "h", "l", "c", "vol", "volCcy", "volCcyQuote", "confirm"]
    df = pd.DataFrame(data["data"], columns=columns)
    df = df.iloc[::-1].reset_index(drop=True)
    for col in ["o", "h", "l", "c", "vol"]:
        df[col] = df[col].astype(float)
    df["ts"] = df["ts"].astype("int64")
    return df


def add_indicators(df):
    df["ema_fast"] = df["c"].ewm(span=EMA_FAST, adjust=False).mean()
    df["ema_slow"] = df["c"].ewm(span=EMA_SLOW, adjust=False).mean()
    df["ema_trend"] = df["c"].ewm(span=EMA_TREND, adjust=False).mean()
    df["vol_ma"] = df["vol"].rolling(window=VOL_MA_PERIOD).mean()

    # 标准 Wilder RSI（与交易软件上的 RSI 一致）
    delta = df["c"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / RSI_PERIOD, adjust=False, min_periods=RSI_PERIOD).mean()
    avg_loss = loss.ewm(alpha=1 / RSI_PERIOD, adjust=False, min_periods=RSI_PERIOD).mean()
    rs = avg_gain / avg_loss
    df["rsi"] = 100 - (100 / (1 + rs))

    # ATR（真实波幅均值）
    prev_close = df["c"].shift(1)
    tr = pd.concat(
        [df["h"] - df["l"], (df["h"] - prev_close).abs(), (df["l"] - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    df["atr"] = tr.rolling(window=ATR_PERIOD).mean()
    return df


def send_alert(message):
    print(f"[触发提醒]\n{message}")
    if FEISHU_WEBHOOK:
        requests.post(
            FEISHU_WEBHOOK,
            json={"msg_type": "text", "content": {"text": message}},
            timeout=5,
        )
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        tg_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        requests.post(
            tg_url,
            json={"chat_id": TELEGRAM_CHAT_ID, "text": message},
            timeout=5,
        )


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def daily_uptrend(inst_id):
    """日线收盘价是否站上日线 EMA200（多周期共振）。取不到数据时返回 None（不阻断信号）。"""
    try:
        ddf = fetch_okx_candles(inst_id, "1D", limit=300)
        ddf = add_indicators(ddf)
        last = ddf.iloc[-1]
        return bool(last["c"] > last["ema_trend"]), float(last["ema_trend"])
    except Exception as e:  # 网络异常时不阻断
        print(f"[WARN] 日线趋势获取失败: {e}")
        return None, None


def fmt_time(ts_ms):
    return datetime.fromtimestamp(int(ts_ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def main():
    df = fetch_okx_candles(INST_ID, BAR, limit=300)
    if len(df) < EMA_TREND + 10:
        print("历史 K 线数据不足以计算 EMA200，跳过本次检查")
        return

    df = add_indicators(df)

    # 只使用已收盘的 K 线，避免盘中假突破
    closed = df[df["confirm"] == "1"].reset_index(drop=True)
    if len(closed) < EMA_TREND + 10:
        print("已收盘 K 线不足，跳过本次检查")
        return

    latest = df.iloc[-1]
    last_closed = closed.iloc[-1]

    # 决定本次要检查的 K 线范围：从上次检查到的下一根开始，补齐漏掉的所有 K 线
    state = load_state()
    last_checked_ts = state.get("last_checked_ts")
    if last_checked_ts is None:
        # 首次运行：只检查最新一根已收盘 K 线，不追溯历史
        indices = [len(closed) - 1]
    else:
        indices = [
            i for i in range(1, len(closed))
            if int(closed.iloc[i]["ts"]) > int(last_checked_ts)
        ]

    daily_up, daily_ema = daily_uptrend(INST_ID)

    curr0 = closed.iloc[-1]
    print(
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
        f"{INST_ID} ({BAR}): {latest['c']:.2f} | 收盘K线({fmt_time(curr0['ts'])}): {curr0['c']:.2f} | "
        f"EMA200: {curr0['ema_trend']:.2f} [{'多头' if curr0['c'] > curr0['ema_trend'] else '空头'}] | "
        f"RSI: {curr0['rsi']:.2f} | 量比: {(curr0['vol'] / curr0['vol_ma']) if curr0['vol_ma'] > 0 else 0:.2f}x | "
        f"ATR: {curr0['atr']:.2f} | 日线趋势: "
        + ("数据缺失" if daily_up is None else ("多头" if daily_up else "空头"))
    )
    print(f"本次检查 K 线数量: {len(indices)}（上次检查: {fmt_time(last_checked_ts) if last_checked_ts else '无记录'}）")

    triggered = False
    for i in indices:
        prev = closed.iloc[i - 1]
        curr = closed.iloc[i]

        close_price = curr["c"]
        ema_trend = curr["ema_trend"]
        rsi_val = curr["rsi"]
        atr_val = curr["atr"]
        vol_ratio = curr["vol"] / curr["vol_ma"] if curr["vol_ma"] > 0 else 0.0
        bar_time = fmt_time(curr["ts"])

        is_golden_cross = prev["ema_fast"] <= prev["ema_slow"] and curr["ema_fast"] > curr["ema_slow"]
        is_death_cross = prev["ema_fast"] >= prev["ema_slow"] and curr["ema_fast"] < curr["ema_slow"]
        is_bull_trend = close_price > ema_trend
        is_vol_confirmed = vol_ratio >= VOL_RATIO_THRESHOLD
        daily_ok = daily_up if (daily_up is not None) else True  # 取不到日线数据时不阻断

        stop_price = close_price - ATR_STOP_MULT * atr_val
        target_price = close_price + ATR_TARGET_MULT * atr_val

        # 信号 1：做多参考（金叉 + 1H 站上 EMA200 + 日线趋势向上 + 放量 + RSI 未超买）
        if is_golden_cross and is_bull_trend and is_vol_confirmed and rsi_val < 70 and (daily_ok or not REQUIRE_DAILY_UPTREND):
            msg = (
                f"【BTC 现货做多信号参考 (1H 趋势过滤版)】\n"
                f"K线时间: {bar_time}\n"
                f"交易对: {INST_ID} ({BAR})\n"
                f"收盘价: {close_price:.2f}（站上 EMA200 {ema_trend:.2f}）\n"
                f"触发条件: EMA{EMA_FAST} 上穿 EMA{EMA_SLOW} (金叉)\n"
                f"成交量确认: 量比 {vol_ratio:.2f}x (≥{VOL_RATIO_THRESHOLD}x)\n"
                f"日线趋势: 站上日线EMA200 {daily_ema:.2f}\n"
                f"RSI({RSI_PERIOD}): {rsi_val:.2f}\n"
                f"ATR({ATR_PERIOD}): {atr_val:.2f}\n"
                f"风控参考: 止损 {stop_price:.2f} (-{ATR_STOP_MULT}xATR) / 目标 {target_price:.2f} (+{ATR_TARGET_MULT}xATR, 盈亏比2:1)"
            )
            send_alert(msg)
            triggered = True
        # 信号 2：风险/离场参考（死叉无条件提醒，不再因超卖被过滤）
        elif is_death_cross:
            trend_note = "已跌破 EMA200，注意下行风险" if not is_bull_trend else "仍位于 EMA200 上方，注意回调"
            msg = (
                f"【BTC 现货注意风险/离场信号 (1H)】\n"
                f"K线时间: {bar_time}\n"
                f"交易对: {INST_ID} ({BAR})\n"
                f"收盘价: {close_price:.2f}\n"
                f"大趋势状态: {trend_note} (EMA200: {ema_trend:.2f})\n"
                f"触发条件: EMA{EMA_FAST} 下穿 EMA{EMA_SLOW} (死叉)\n"
                f"量比: {vol_ratio:.2f}x | RSI({RSI_PERIOD}): {rsi_val:.2f}"
            )
            send_alert(msg)
            triggered = True
        elif is_golden_cross:
            reasons = []
            if not is_bull_trend:
                reasons.append("未站上EMA200")
            if not is_vol_confirmed:
                reasons.append(f"量比{vol_ratio:.2f}x不足")
            if rsi_val >= 70:
                reasons.append(f"RSI {rsi_val:.2f} 超买")
            if not daily_ok:
                reasons.append("日线趋势未向上")
            print(f"[{bar_time}] 出现金叉，但未通过过滤（{'、'.join(reasons)}），已忽略假信号。")

    if not triggered:
        print("本次检查未触发进场/离场信号。")

    # 记录检查进度（用本次实际检查过的最新一根已收盘 K 线）
    new_checked = indices[-1] if indices else (len(closed) - 1)
    state["last_checked_ts"] = int(closed.iloc[new_checked]["ts"])
    save_state(state)


if __name__ == "__main__":
    main()
