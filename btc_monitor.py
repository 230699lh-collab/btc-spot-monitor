import os
import requests
import pandas as pd
from datetime import datetime

# ================= 1. 基础配置 =================
INST_ID = "BTC-USDT"       # 监控交易对，可改为 BTC-USDC
BAR = "1H"                 # 升级为 1 小时周期，减少震荡假信号

# 从 GitHub Secrets / 环境变量中安全读取
FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# 策略参数
EMA_FAST = 7
EMA_SLOW = 25
EMA_TREND = 200            # 大趋势过滤均线
RSI_PERIOD = 14
VOL_MA_PERIOD = 20         # 成交量均线周期
VOL_RATIO_THRESHOLD = 1.0  # 放量阈值：当前成交量需 >= 均量的 1.0 倍（想更严格可改为 1.2）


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
    return df


def add_indicators(df):
    df["ema_fast"] = df["c"].ewm(span=EMA_FAST, adjust=False).mean()
    df["ema_slow"] = df["c"].ewm(span=EMA_SLOW, adjust=False).mean()
    df["ema_trend"] = df["c"].ewm(span=EMA_TREND, adjust=False).mean()

    # 计算成交量均线
    df["vol_ma"] = df["vol"].rolling(window=VOL_MA_PERIOD).mean()

    # 计算 RSI
    delta = df["c"].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=RSI_PERIOD).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=RSI_PERIOD).mean()
    rs = gain / loss
    df["rsi"] = 100 - (100 / (1 + rs))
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


def main():
    df = fetch_okx_candles(INST_ID, BAR, limit=300)
    if len(df) < EMA_TREND + 10:
        print("历史 K 线数据不足以计算 EMA200，跳过本次检查")
        return

    df = add_indicators(df)

    # 使用已收盘的倒数第 2 根 K 线 (curr) 和倒数第 3 根 (prev) 做判断，避免盘中假突破
    prev = df.iloc[-3]
    curr = df.iloc[-2]
    latest_price = df.iloc[-1]["c"]

    close_price = curr["c"]
    ema_trend = curr["ema_trend"]
    rsi_val = curr["rsi"]
    vol_ratio = curr["vol"] / curr["vol_ma"] if curr["vol_ma"] > 0 else 0.0

    trend_status = "多头(站上EMA200)" if close_price > ema_trend else "空头(位于EMA200下方)"

    print(
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
        f"{INST_ID} ({BAR}): {latest_price:.2f} | "
        f"EMA200: {ema_trend:.2f} [{trend_status}] | "
        f"RSI: {rsi_val:.2f} | 量比: {vol_ratio:.2f}x"
    )

    is_golden_cross = prev["ema_fast"] <= prev["ema_slow"] and curr["ema_fast"] > curr["ema_slow"]
    is_death_cross = prev["ema_fast"] >= prev["ema_slow"] and curr["ema_fast"] < curr["ema_slow"]
    is_bull_trend = close_price > ema_trend
    is_vol_confirmed = vol_ratio >= VOL_RATIO_THRESHOLD

    # 信号 1：做多参考（金叉 + 站上 EMA200 + 成交量确认 + 未极度超买）
    if is_golden_cross and is_bull_trend and is_vol_confirmed and rsi_val < 70:
        msg = (
            f"【BTC 现货做多信号参考 (1H 趋势过滤版)】\n"
            f"交易对: {INST_ID} ({BAR})\n"
            f"当前价格: {latest_price:.2f}\n"
            f"收盘位置: {close_price:.2f} (位于 EMA200 {ema_trend:.2f} 上方)\n"
            f"触发条件: EMA{EMA_FAST} 上穿 EMA{EMA_SLOW} (金叉)\n"
            f"成交量确认: 量比 {vol_ratio:.2f}x (大于 {VOL_RATIO_THRESHOLD}x)\n"
            f"当前 RSI({RSI_PERIOD}): {rsi_val:.2f}\n"
            f"风控参考: 可参考近期波段低点或 EMA200 设止损"
        )
        send_alert(msg)

    # 信号 2：风险/离场参考（死叉 + 未极度超卖）
    elif is_death_cross and rsi_val > 30:
        trend_note = "已跌破 EMA200，注意下行风险" if not is_bull_trend else "仍位于 EMA200 上方，留意是否回调支撑"
        msg = (
            f"【BTC 现货注意风险/离场信号 (1H)】\n"
            f"交易对: {INST_ID} ({BAR})\n"
            f"当前价格: {latest_price:.2f}\n"
            f"大趋势状态: {trend_note} (EMA200: {ema_trend:.2f})\n"
            f"触发条件: EMA{EMA_FAST} 下穿 EMA{EMA_SLOW} (死叉)\n"
            f"量比: {vol_ratio:.2f}x | RSI({RSI_PERIOD}): {rsi_val:.2f}"
        )
        send_alert(msg)
    else:
        if is_golden_cross:
            print("出现金叉，但未通过 EMA200 趋势或成交量过滤，已忽略假信号。")
        else:
            print("本次检查未触发进场/离场信号。")


if __name__ == "__main__":
    main()
