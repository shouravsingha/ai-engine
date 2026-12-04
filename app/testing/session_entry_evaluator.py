"""
Session-Wise Institutional Entry Evaluator — Empirical Edge Verification
Evaluates the 4 major institutional entry models across trading sessions:
1. Sniper Confirmation Entry (Displacement + Wick)
2. FVG 50% Mitigation Entry (Consequent Encroachment)
3. Breakout & Retest Entry (BOS + Level Retest)
4. Liquidity Sweep Reversal Entry (Judas Swing / Fakeout)

Sessions Analyzed:
- Asian Session: 00:00 - 08:00 UTC
- London Session: 08:00 - 11:30 UTC
- NY Overlap Session: 13:30 - 16:30 UTC
- Off-Hours: Outside above windows
"""

import math
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np
import MetaTrader5 as mt5

from app.data.market_data import compute_atr, compute_ema, compute_vwap, detect_recent_fvg
from app.data.market_data import detect_h4_supply_demand_zones, analyze_d1_bias_and_liquidity


def get_utc_session(dt: datetime) -> str:
    """Classifies UTC datetime into active market session."""
    h = dt.hour
    m = dt.minute
    total_min = h * 60 + m

    # Asian: 00:00 - 08:00 UTC (0 - 480 min)
    if 0 <= total_min < 480:
        return "ASIAN"
    # London: 08:00 - 11:30 UTC (480 - 690 min)
    elif 480 <= total_min < 690:
        return "LONDON"
    # NY Overlap: 13:30 - 16:30 UTC (810 - 990 min)
    elif 810 <= total_min < 990:
        return "NY_OVERLAP"
    else:
        return "OFF_HOURS"


class SessionEntrySimulator:
    def __init__(self, symbol: str = "XAUUSDm", min_rr: float = 2.0):
        self.symbol = symbol
        self.min_rr = min_rr

    def load_historical_data(self, count: int = 2000) -> pd.DataFrame:
        """Loads M5 historical candle data from MT5."""
        if not mt5.initialize(r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"):
            mt5.initialize()
        
        rates = mt5.copy_rates_from_pos(self.symbol, mt5.TIMEFRAME_M5, 0, count)
        if rates is None or len(rates) == 0:
            return pd.DataFrame()
        
        df = pd.DataFrame(rates)
        df["dt"] = pd.to_datetime(df["time"], unit="s", utc=True)
        df["session"] = df["dt"].apply(get_utc_session)
        df["atr"] = compute_atr(df, 14)
        df["ema20"] = compute_ema(df["close"], 20)
        df["ema50"] = compute_ema(df["close"], 50)
        df["vwap"] = compute_vwap(df)
        return df

    def simulate_forward_outcome(
        self,
        df: pd.DataFrame,
        start_idx: int,
        side: str,
        entry: float,
        sl: float,
        tp: float,
        max_bars: int = 40
    ) -> Dict[str, Any]:
        """
        Simulates bar-by-bar outcome forward from start_idx until SL, TP, or max_bars expiration.
        """
        risk = abs(entry - sl)
        if risk <= 0:
            return {"outcome": "INVALID", "pnl_r": 0.0, "bars_held": 0}

        for i in range(start_idx + 1, min(start_idx + max_bars + 1, len(df))):
            bar = df.iloc[i]
            b_high = float(bar["high"])
            b_low = float(bar["low"])

            if side == "BUY":
                if b_low <= sl:
                    return {"outcome": "LOSS", "pnl_r": -1.0, "bars_held": i - start_idx, "exit_price": sl}
                if b_high >= tp:
                    return {"outcome": "WIN", "pnl_r": self.min_rr, "bars_held": i - start_idx, "exit_price": tp}
            else:  # SELL
                if b_high >= sl:
                    return {"outcome": "LOSS", "pnl_r": -1.0, "bars_held": i - start_idx, "exit_price": sl}
                if b_low <= tp:
                    return {"outcome": "WIN", "pnl_r": self.min_rr, "bars_held": i - start_idx, "exit_price": tp}

        # Expired: evaluate market close at max_bars
        last_close = float(df.iloc[min(start_idx + max_bars, len(df) - 1)]["close"])
        unrealized = (last_close - entry) if side == "BUY" else (entry - last_close)
        r_pnl = round(unrealized / risk, 2)
        outcome = "WIN" if r_pnl > 0.5 else ("LOSS" if r_pnl < -0.5 else "BREAKEVEN")
        return {"outcome": outcome, "pnl_r": r_pnl, "bars_held": max_bars, "exit_price": last_close}

    def evaluate_all_setups(self, df: pd.DataFrame) -> List[Dict[str, Any]]:
        """
        Runs exhaustive scan across historical data for all 4 setup types.
        """
        trades: List[Dict[str, Any]] = []

        # Iterate bars leaving 50 bars warmup and 40 bars for forward simulation
        for i in range(50, len(df) - 45):
            window = df.iloc[:i + 1]
            curr_bar = df.iloc[i]
            prev_bar = df.iloc[i - 1]
            atr = float(curr_bar["atr"])
            if atr <= 0 or math.isnan(atr):
                continue

            session = curr_bar["session"]
            dt = curr_bar["dt"]
            c_close = float(curr_bar["close"])
            c_open = float(curr_bar["open"])
            c_high = float(curr_bar["high"])
            c_low = float(curr_bar["low"])
            ema20 = float(curr_bar["ema20"])
            ema50 = float(curr_bar["ema50"])
            vwap = float(curr_bar["vwap"])

            trend = "BUY" if ema20 > ema50 else ("SELL" if ema20 < ema50 else "NEUTRAL")

            # -------------------------------------------------------------
            # TYPE 1: SNIPER CONFIRMATION (Displacement + Wick)
            # -------------------------------------------------------------
            body = abs(c_close - c_open)
            min_disp = atr * 0.7
            # Look for recent displacement in last 3 bars + current rejection wick
            if trend == "BUY":
                lower_wick = min(c_open, c_close) - c_low
                has_disp = any((float(window.iloc[-k]["close"]) - float(window.iloc[-k]["open"])) >= min_disp for k in (2, 3, 4))
                if has_disp and lower_wick >= (body * 0.7) and lower_wick >= (atr * 0.25):
                    entry = c_close
                    sl = round(c_low - (atr * 0.4), 2)
                    risk = entry - sl
                    if 0 < risk <= (atr * 2.2):
                        tp = round(entry + (risk * self.min_rr), 2)
                        res = self.simulate_forward_outcome(df, i, "BUY", entry, sl, tp)
                        trades.append({
                            "entry_type": "TYPE_1_SNIPER",
                            "session": session,
                            "symbol": self.symbol,
                            "time": dt,
                            "side": "BUY",
                            "entry": entry,
                            "sl": sl,
                            "tp": tp,
                            **res
                        })
            elif trend == "SELL":
                upper_wick = c_high - max(c_open, c_close)
                has_disp = any((float(window.iloc[-k]["open"]) - float(window.iloc[-k]["close"])) >= min_disp for k in (2, 3, 4))
                if has_disp and upper_wick >= (body * 0.7) and upper_wick >= (atr * 0.25):
                    entry = c_close
                    sl = round(c_high + (atr * 0.4), 2)
                    risk = sl - entry
                    if 0 < risk <= (atr * 2.2):
                        tp = round(entry - (risk * self.min_rr), 2)
                        res = self.simulate_forward_outcome(df, i, "SELL", entry, sl, tp)
                        trades.append({
                            "entry_type": "TYPE_1_SNIPER",
                            "session": session,
                            "symbol": self.symbol,
                            "time": dt,
                            "side": "SELL",
                            "entry": entry,
                            "sl": sl,
                            "tp": tp,
                            **res
                        })

            # -------------------------------------------------------------
            # TYPE 2: FVG 50% MITIGATION (Consequent Encroachment)
            # -------------------------------------------------------------
            if len(window) >= 5:
                # Check for Bullish FVG created 2-4 bars ago
                bar_minus3 = window.iloc[-4]
                bar_minus1 = window.iloc[-2]
                if float(bar_minus1["low"]) > float(bar_minus3["high"]) + (atr * 0.2):
                    fvg_top = float(bar_minus1["low"])
                    fvg_bot = float(bar_minus3["high"])
                    fvg_eq = round((fvg_top + fvg_bot) / 2.0, 2)
                    # Current bar mitigated (dipped into) FVG equilibrium
                    if c_low <= fvg_eq <= c_high and trend == "BUY":
                        entry = fvg_eq
                        sl = round(fvg_bot - (atr * 0.3), 2)
                        risk = entry - sl
                        if 0 < risk <= (atr * 2.0):
                            tp = round(entry + (risk * self.min_rr), 2)
                            res = self.simulate_forward_outcome(df, i, "BUY", entry, sl, tp)
                            trades.append({
                                "entry_type": "TYPE_2_FVG_MITIGATION",
                                "session": session,
                                "symbol": self.symbol,
                                "time": dt,
                                "side": "BUY",
                                "entry": entry,
                                "sl": sl,
                                "tp": tp,
                                **res
                            })
                # Check for Bearish FVG created 2-4 bars ago
                elif float(bar_minus3["low"]) > float(bar_minus1["high"]) + (atr * 0.2):
                    fvg_top = float(bar_minus3["low"])
                    fvg_bot = float(bar_minus1["high"])
                    fvg_eq = round((fvg_top + fvg_bot) / 2.0, 2)
                    if c_low <= fvg_eq <= c_high and trend == "SELL":
                        entry = fvg_eq
                        sl = round(fvg_top + (atr * 0.3), 2)
                        risk = sl - entry
                        if 0 < risk <= (atr * 2.0):
                            tp = round(entry - (risk * self.min_rr), 2)
                            res = self.simulate_forward_outcome(df, i, "SELL", entry, sl, tp)
                            trades.append({
                                "entry_type": "TYPE_2_FVG_MITIGATION",
                                "session": session,
                                "symbol": self.symbol,
                                "time": dt,
                                "side": "SELL",
                                "entry": entry,
                                "sl": sl,
                                "tp": tp,
                                **res
                            })

            # -------------------------------------------------------------
            # TYPE 3: BREAKOUT & RETEST (BOS + Retest)
            # -------------------------------------------------------------
            recent_swings = window.iloc[-25:-5]
            if len(recent_swings) >= 15:
                swing_h = float(recent_swings["high"].max())
                swing_l = float(recent_swings["low"].min())

                # Bullish Breakout & Retest: Broke above swing_h in last 5 bars, now testing swing_h as support
                if prev_bar["high"] > swing_h and (c_low <= swing_h + (atr * 0.2) <= c_high) and c_close >= swing_h:
                    entry = c_close
                    sl = round(swing_h - (atr * 0.5), 2)
                    risk = entry - sl
                    if 0 < risk <= (atr * 2.5):
                        tp = round(entry + (risk * self.min_rr), 2)
                        res = self.simulate_forward_outcome(df, i, "BUY", entry, sl, tp)
                        trades.append({
                            "entry_type": "TYPE_3_BREAKOUT_RETEST",
                            "session": session,
                            "symbol": self.symbol,
                            "time": dt,
                            "side": "BUY",
                            "entry": entry,
                            "sl": sl,
                            "tp": tp,
                            **res
                        })
                # Bearish Breakout & Retest: Broke below swing_l in last 5 bars, now testing swing_l as resistance
                elif prev_bar["low"] < swing_l and (c_low <= swing_l - (atr * 0.2) <= c_high) and c_close <= swing_l:
                    entry = c_close
                    sl = round(swing_l + (atr * 0.5), 2)
                    risk = sl - entry
                    if 0 < risk <= (atr * 2.5):
                        tp = round(entry - (risk * self.min_rr), 2)
                        res = self.simulate_forward_outcome(df, i, "SELL", entry, sl, tp)
                        trades.append({
                            "entry_type": "TYPE_3_BREAKOUT_RETEST",
                            "session": session,
                            "symbol": self.symbol,
                            "time": dt,
                            "side": "SELL",
                            "entry": entry,
                            "sl": sl,
                            "tp": tp,
                            **res
                        })

            # -------------------------------------------------------------
            # TYPE 4: LIQUIDITY SWEEP REVERSAL (Judas Swing Fakeout)
            # -------------------------------------------------------------
            sweep_lookback = window.iloc[-20:-2]
            if len(sweep_lookback) >= 15:
                sh = float(sweep_lookback["high"].max())
                sl_level = float(sweep_lookback["low"].min())

                # Bearish Sweep (BSL Swept): Spiked above sh, closed back below sh with upper wick
                if c_high > sh and c_close < sh:
                    upper_wick = c_high - max(c_open, c_close)
                    if upper_wick >= (body * 0.6) and upper_wick >= (atr * 0.2):
                        entry = c_close
                        sl = round(c_high + (atr * 0.3), 2)
                        risk = sl - entry
                        if 0 < risk <= (atr * 2.2):
                            tp = round(entry - (risk * self.min_rr), 2)
                            res = self.simulate_forward_outcome(df, i, "SELL", entry, sl, tp)
                            trades.append({
                                "entry_type": "TYPE_4_LIQUIDITY_SWEEP",
                                "session": session,
                                "symbol": self.symbol,
                                "time": dt,
                                "side": "SELL",
                                "entry": entry,
                                "sl": sl,
                                "tp": tp,
                                **res
                            })
                # Bullish Sweep (SSL Swept): Spiked below sl_level, closed back above sl_level with lower wick
                elif c_low < sl_level and c_close > sl_level:
                    lower_wick = min(c_open, c_close) - c_low
                    if lower_wick >= (body * 0.6) and lower_wick >= (atr * 0.2):
                        entry = c_close
                        sl = round(c_low - (atr * 0.3), 2)
                        risk = entry - sl
                        if 0 < risk <= (atr * 2.2):
                            tp = round(entry + (risk * self.min_rr), 2)
                            res = self.simulate_forward_outcome(df, i, "BUY", entry, sl, tp)
                            trades.append({
                                "entry_type": "TYPE_4_LIQUIDITY_SWEEP",
                                "session": session,
                                "symbol": self.symbol,
                                "time": dt,
                                "side": "BUY",
                                "entry": entry,
                                "sl": sl,
                                "tp": tp,
                                **res
                            })

        return trades


def analyze_trade_metrics(trades: List[Dict[str, Any]]) -> pd.DataFrame:
    """Aggregates trades into session x setup statistical matrix."""
    if not trades:
        return pd.DataFrame()

    df = pd.DataFrame(trades)
    results = []

    for (entry_type, session), group in df.groupby(["entry_type", "session"]):
        total_trades = len(group)
        if total_trades == 0:
            continue
        wins = len(group[group["outcome"] == "WIN"])
        losses = len(group[group["outcome"] == "LOSS"])
        win_rate = round((wins / total_trades) * 100.0, 1)

        total_r_gain = group[group["pnl_r"] > 0]["pnl_r"].sum()
        total_r_loss = abs(group[group["pnl_r"] < 0]["pnl_r"].sum())
        profit_factor = round(total_r_gain / total_r_loss, 2) if total_r_loss > 0 else 99.0
        net_r = round(group["pnl_r"].sum(), 2)

        # Drawdown calculation
        cumulative_r = group["pnl_r"].cumsum()
        peak = cumulative_r.cummax()
        drawdown = peak - cumulative_r
        max_dd = round(drawdown.max(), 2) if len(drawdown) > 0 else 0.0

        results.append({
            "Entry Type": entry_type,
            "Session": session,
            "Total Trades": total_trades,
            "Wins": wins,
            "Losses": losses,
            "Win Rate (%)": win_rate,
            "Profit Factor": profit_factor,
            "Net R": net_r,
            "Max DD (R)": max_dd
        })

    res_df = pd.DataFrame(results)
    if not res_df.empty:
        res_df = res_df.sort_values(by=["Session", "Profit Factor"], ascending=[True, False])
    return res_df


if __name__ == "__main__":
    print("=================================================================")
    print("🚀 Running Session-Wise Institutional Entry Edge Evaluation...")
    print("=================================================================\n")

    for symbol in ["XAUUSDm", "BTCUSDm"]:
        print(f"\n>>> Analyzing {symbol} on 1,000 M5 bars...")
        sim = SessionEntrySimulator(symbol=symbol, min_rr=2.0)
        df_candles = sim.load_historical_data(count=1000)
        if df_candles.empty:
            print(f"❌ Failed to load candles for {symbol}")
            continue

        trades = sim.evaluate_all_setups(df_candles)
        print(f"Total simulated opportunities found: {len(trades)}")
        metrics = analyze_trade_metrics(trades)
        print(metrics.to_string(index=False))
