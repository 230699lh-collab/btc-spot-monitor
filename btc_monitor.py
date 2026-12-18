import os
import requests
import pandas as pd
from datetime import datetime

# ================= 1. 基础配置 =================
INST_ID = "BTC-USDC"       # 监控交易对，可改为 BTC-USDT
BAR = "15m"                # 建议与 GitHub Actions 定时频率保持一致（如 15m / 1H）

# 从环境变量读取（GitHub Actions Secrets / 本地 run_monitor.bat 都会设置）
FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

EMA_FAST = 7
EMA_SLOW = 25
RSI_PERIOD = 14


def fetch_okx_candles(inst_id, bar, limit=100):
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
    df = fetch_okx_candles(INST_ID, BAR)
    if len(df) <= EMA_SLOW + 5:
        print("数据不足，跳过本次检查")
        return
    df = add_indicators(df)
    prev = df.iloc[-3]
    curr = df.iloc[-2]
    price = df.iloc[-1]["c"]
    rsi_val = curr["rsi"]
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {INST_ID}: {price:.2f} | RSI: {rsi_val:.2f}")

    # 信号 1：金叉
    if prev["ema_fast"] <= prev["ema_slow"] and curr["ema_fast"] > curr["ema_slow"] and rsi_val < 70:
        msg = (
            f"【BTC 现货做多信号参考】\n"
            f"交易对: {INST_ID} ({BAR})\n"
            f"当前价格: {price:.2f}\n"
            f"触发条件: EMA{EMA_FAST} 上穿 EMA{EMA_SLOW} (金叉)\n"
            f"当前 RSI({RSI_PERIOD}): {rsi_val:.2f}"
        )
        send_alert(msg)
    # 信号 2：死叉
    elif prev["ema_fast"] >= prev["ema_slow"] and curr["ema_fast"] < curr["ema_slow"] and rsi_val > 30:
        msg = (
            f"【BTC 现货注意风险/离场信号】\n"
            f"交易对: {INST_ID} ({BAR})\n"
            f"当前价格: {price:.2f}\n"
            f"触发条件: EMA{EMA_FAST} 下穿 EMA{EMA_SLOW} (死叉)\n"
            f"当前 RSI({RSI_PERIOD}): {rsi_val:.2f}"
        )
        send_alert(msg)
    else:
        print("本次检查未触发进场/离场信号。")


if __name__ == "__main__":
    main()
