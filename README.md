# Disciplined XAUUSDm Quant Trading Engine (v3.0)

A high-conviction, deterministic algorithmic trading engine built for **XAUUSDm (Gold)** on MetaTrader 5 (Exness), powered by Gemini for structural proposal and a non-negotiable deterministic risk & rules gatekeeper.

---

## 🏛️ Hard Architecture Rule

> **Gemini Proposes; Deterministic Code Decides.**

- **Gemini Brain** outputs strict, schema-validated JSON: `bias`, `setup_type`, `entry`, `sl`, `tp`, `confidence`, `confluences`, `reasoning`.
- **Deterministic Rules Engine** validates every proposal against hard math, market structure, and risk caps. It has complete **VETO** authority.
- Gemini can **never** override risk limits, session filters, stop loss requirements, or trailing rules.
- Any malformed JSON, timeout, or low confidence (< 60%) = **NO TRADE**.

---

## ⚙️ Configuration (`config.yaml`)

**Every single threshold is configurable in `config.yaml` — zero magic numbers in code.**

Key settings:
- **Allowed Sessions:** London (08:00–11:30 UTC), NY Overlap (13:30–16:30 UTC).
- **Spread Filter:** Absolute max $0.45, max 1.5× rolling 1-hour average.
- **News Blackout:** 30 min before / 15 min after high-impact events.
- **Daily Caps:** Max 2% daily loss, max 6 trades/day, 60-min pause after 2 consecutive losses, stop day after 3.
- **Position Limits:** Max 1 open position (max 2 only for intraday on different bias timeframe).
- **Position Sizing:** Scalp (0.25%–0.50% equity), Intraday (0.50%–1.00% equity).

---

## 🎯 The 3 Allowed Setups Only

1. **Trend Pullback:** Pullback to EMA20 / VWAP in HTF trend direction with rejection candle.
2. **Liquidity Sweep:** Reversal after prior swing high/low was swept with wick and closed back inside.
3. **Breakout + Retest:** Structural breakout with verified retest & hold.

*All setups require $\ge 3$ confluences and must trade in HTF bias direction.*

---

## 🛡️ Trade Management (Runs on Candle Close, Not Ticks)

### Scalp
- At **+1.0R**: Close 50% partial.
- On structure confirmation: Move SL to **cost-covered Breakeven** (entry + spread + commission + buffer).
- From **+1.5R**: Dynamic trailing stop behind M1/M5 swing $\pm 0.3 \times \text{ATR}$.
- **Time Stop:** Auto-close if no progress in 12 M5 candles.

### Intraday
- At **+1.5R**: Close 40% partial.
- On M15 structure break: Move SL to cost-covered Breakeven.
- From **+2.0R**: Dynamic trailing stop behind M15 swing $\pm 0.5 \times \text{ATR}$ (or Chandelier).
- **Time Stop:** Auto-close if no progress in 10 M15 candles.

### Universal Safety Rules
- **Never move SL before +1.0R.**
- **SL strictly moves in profit direction only** (never retreats).
- **No SL modifications during abnormal spread spikes.**
- **Close / protect all positions before broker rollover (21:45 UTC).**

---

## 🚀 Running the Engine

### 1. Environment Setup
Create or update `.env` in the root folder:
```bash
GEMINI_API_KEY="your-gemini-api-key"
TELEGRAM_TOKEN="your-telegram-bot-token"
TELEGRAM_CHAT_ID="your-telegram-chat-id"

# MT5 Exness Credentials
MT5_ACCOUNT="your-account-number"
MT5_PASSWORD="your-mt5-password"
MT5_SERVER="Exness-MT5Trial7"
MT5_PATH="C:\\Program Files\\MetaTrader 5 EXNESS\\terminal64.exe"
```

### 2. Run All Unit Tests
Verify the entire 25-test deterministic validation suite:
```powershell
python -m unittest discover -s app/testing -p "test_*.py"
```

### 3. Run Replay / Backtest on Historical Candles
```powershell
python -c "from app.testing.replay_engine import ReplayEngine; import pandas as pd; re = ReplayEngine(); df = pd.read_csv('data/historical_m5.csv') if False else None"
```

### 4. Start Live / Demo Trading Engine
```powershell
uvicorn main:app --host 0.0.0.0 --port 8000
```
Or execute the startup batch file:
```cmd
start_ai_trader.bat
```

---

## 📱 Telegram Commands

- `/status` — Real-time connection, balance, equity, open trades, and daily PnL.
- `/pause` — Pauses new order entries while maintaining active trade defenses.
- `/resume` — Resumes live order generation.
- `/closeall` — Emergency flatten all positions immediately.
- `/report` — Today's performance report (win rate, avg R, profit factor, BE exit rate).
- `/suggest` — MAE / MFE threshold optimization suggestions based on empirical data.

---

## 📅 Testing & Validation Roadmap Before Scaling
1. **Unit Testing:** All 25 deterministic unit tests must pass $\to$ **DONE ✅**
2. **Demo Forward Validation:** Run on Exness Demo account for at least 4 weeks.
3. **Live Micro Phase:** Start live with minimum lot size (0.01 lot) with daily risk ceiling enforced.
4. **Scale Gradually:** Scale risk from 0.25% up to 0.50% only after achieving measured positive expectancy ($N \ge 30$ trades, Sharpe $> 1.0$).
