# BTC Spot Monitor

监控 OKX BTC 现货 1 小时 K 线，EMA7 上穿/下穿 EMA25（金叉/死叉）且满足 EMA200 趋势过滤、成交量确认与 RSI14 条件时，通过飞书机器人推送提醒。每小时由 GitHub Actions 自动运行一次。

## 文件

- `btc_monitor.py` — 核心盯盘脚本（交易对、K 线周期、指标参数都在顶部配置）
- `requirements.txt` — 依赖：requests、pandas
- `.github/workflows/monitor.yml` — GitHub Actions 定时任务（每小时第 5 分钟）
- `run_monitor.bat` — 仅本地使用，含 Webhook 地址，已被 .gitignore 排除

## 首次配置

1. 在 GitHub 新建一个仓库（建议 Private；Public 也可，因为代码里不含密钥）。
2. 把本文件夹里的 `btc_monitor.py`、`requirements.txt`、`README.md`、`.gitignore` 以及 `.github/` 上传/提交到仓库。**不要上传 `run_monitor.bat`。**
3. 仓库 Settings → Secrets and variables → Actions → New repository secret：
   - 名称 `FEISHU_WEBHOOK`，值为飞书自定义机器人地址
   - （可选）`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`
4. 打开 Actions 标签页 → BTC Spot Monitor → Run workflow 手动跑一次验证。
5. 之后会每小时自动运行；有信号时飞书会收到消息，无信号则只在运行日志里打印行情。

## 本地运行

装好 Python 后双击 `run_monitor.bat` 即可（需要先 `pip install -r requirements.txt`）。
