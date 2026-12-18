# BTC Spot Monitor

监控 OKX BTC-USDT 1 小时 K 线。EMA7 上穿 EMA25（金叉）且满足过滤条件时推送做多参考；EMA7 下穿 EMA25（死叉）时无条件推送风险提醒。每小时由 GitHub Actions 自动运行一次。

## 规则

- **做多信号**：EMA7 上穿 EMA25 + 1H 收盘价在 EMA200 上方 + 日线收盘价在日线 EMA200 上方（多周期共振）+ 量比 ≥ 1.2 + RSI14(标准Wilder) < 70；消息附带 ATR14 计算的止损/目标参考（1.5x / 3.0x ATR，盈亏比 2:1）
- **风险信号**：EMA7 下穿 EMA25，无条件推送（不因超卖过滤掉大跌信号）
- **防漏信号**：`state.json` 记录上次检查到哪根 K 线，GitHub Actions 每次运行后自动提交；即使定时任务延迟，下次会补齐期间所有 K 线，且同一根 K 线不会重复提醒
- 判断只用已收盘 K 线

## 文件

- `btc_monitor.py` — 核心盯盘脚本（参数都在顶部）
- `backtest.py` — 历史回测脚本（`python backtest.py 8000`，需先 `pip install -r requirements.txt`）
- `requirements.txt` — 依赖：requests、pandas
- `.github/workflows/monitor.yml` — GitHub Actions 定时任务（每小时第 5 分钟，含状态保存步骤）
- `run_monitor.bat` — 仅本地使用，含 Webhook 地址，已被 .gitignore 排除
- `state.json` — 检查进度（由脚本自动生成/更新，不要手动改）

## 配置

仓库 Settings → Secrets and variables → Actions 中 `FEISHU_WEBHOOK` 已配置。本地运行双击 `run_monitor.bat`。
