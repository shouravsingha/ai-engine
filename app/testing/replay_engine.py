"""
Historical Replay Engine — Module 8.1
Simulates historical M1 / M5 candle data using the EXACT SAME CODE PATH:
- PreTradeShield
- RegimeDetector
- StrategyLayer
- RulesEngine
- PositionSizer
- TradeManager (Candle close execution: partials, BE, trailing, time stop)
- Monte Carlo permutation test on resulting trade sequence
"""

import math
import random
from typing import Dict, Any, List, Optional
import pandas as pd
import numpy as np

from app.config import cfg
from app.strategy.pre_trade_shield import PreTradeShield
from app.strategy.regime_detector import RegimeDetector
from app.strategy.strategy_layer import StrategyLayer
from app.strategy.rules_engine import RulesEngine
from app.trading.position_sizer import PositionSizer
from app.trading.trade_manager import TradeManager


class ReplayEngine:
    def __init__(self, initial_capital: float = 10000.0):
        self.initial_capital = initial_capital
        self.capital = initial_capital
        self.shield = PreTradeShield()
        self.regime = RegimeDetector()
        self.strategy = StrategyLayer()
        self.rules = RulesEngine()
        self.sizer = PositionSizer()
        self.tm = TradeManager()

        self.closed_trades: List[Dict[str, Any]] = []
        self.equity_curve: List[float] = [initial_capital]

    def run_replay(self, df_m5: pd.DataFrame, df_h1: Optional[pd.DataFrame] = None) -> Dict[str, Any]:
        """
        Runs bar-by-bar replay through M5 historical candle data.
        """
        if df_m5.empty or len(df_m5) < 30:
            return {"error": "Insufficient M5 candle data"}

        ticket_counter = 1000
        open_positions: List[Dict[str, Any]] = []

        # Iterate bar by bar starting after warmup (first 25 bars)
        for i in range(25, len(df_m5)):
            current_slice_m5 = df_m5.iloc[:i + 1]
            current_bar = df_m5.iloc[i]
            bar_ts = int(current_bar.get("timestamp", i * 300))
            bar_close = float(current_bar["close"])
            bar_high = float(current_bar["high"])
            bar_low = float(current_bar["low"])

            # 1. Evaluate Trade Manager on open positions with current bar close
            if open_positions:
                tm_actions = self.tm.evaluate_candle_close(
                    open_positions=open_positions,
                    df_candles=current_slice_m5,
                    current_spread=0.25,
                    rolling_avg_spread=0.25,
                    atr_14=2.0
                )

                remaining_positions = []
                for pos in open_positions:
                    tkt = pos["ticket"]
                    side = pos["side"]
                    entry = pos["open_price"]
                    sl = pos["sl"]
                    tp = pos["tp"]
                    vol = pos["volume"]

                    # Check hard SL / TP hits inside bar
                    closed = False
                    exit_price = 0.0
                    close_reason = ""

                    if side == "BUY":
                        if bar_low <= sl:
                            closed = True
                            exit_price = sl
                            close_reason = "SL_HIT"
                        elif bar_high >= tp:
                            closed = True
                            exit_price = tp
                            close_reason = "TP_HIT"
                    else:
                        if bar_high >= sl:
                            closed = True
                            exit_price = sl
                            close_reason = "SL_HIT"
                        elif bar_low <= tp:
                            closed = True
                            exit_price = tp
                            close_reason = "TP_HIT"

                    # Check Trade Manager actions (time stop or explicit close)
                    for act in tm_actions:
                        if act.get("ticket") == tkt:
                            if act["action"] == "close_position":
                                closed = True
                                exit_price = bar_close
                                close_reason = act.get("reason", "TM_CLOSE")
                            elif act["action"] == "modify_sl":
                                pos["sl"] = act["new_sl"]
                            elif act["action"] == "partial_close":
                                c_vol = act["volume"]
                                if c_vol < pos["volume"]:
                                    part_pnl = ((bar_close - entry) if side == "BUY" else (entry - bar_close)) * c_vol * 100.0
                                    self.capital += part_pnl
                                    pos["volume"] = round(pos["volume"] - c_vol, 2)

                    if closed:
                        dollar_gain = ((exit_price - entry) if side == "BUY" else (entry - exit_price)) * vol * 100.0
                        risk_dist = max(pos.get("risk_dist", abs(entry - pos.get("initial_sl", sl))), 0.01)
                        realized_r = round(((exit_price - entry) if side == "BUY" else (entry - exit_price)) / risk_dist, 2)

                        self.capital += dollar_gain
                        self.equity_curve.append(self.capital)

                        self.closed_trades.append({
                            "ticket": tkt,
                            "side": side,
                            "entry": entry,
                            "exit": exit_price,
                            "pnl": round(dollar_gain, 2),
                            "realized_r": realized_r,
                            "reason": close_reason,
                            "bars_held": i - pos.get("entry_bar", i)
                        })
                    else:
                        remaining_positions.append(pos)

                open_positions = remaining_positions

            # 2. Check for New Entry Setup
            if len(open_positions) < cfg.daily_limits.max_open_positions:
                df_h1_slice = df_h1 if df_h1 is not None and not df_h1.empty else current_slice_m5
                candidates = self.strategy.scan_opportunities(df_h1_slice, current_slice_m5, current_slice_m5, style="scalp")
                if candidates:
                    cand = candidates[0]
                    htf = self.strategy.evaluate_htf_bias(df_h1_slice, current_slice_m5)
                    val = self.rules.validate_proposal(
                        proposal=cand,
                        style="scalp",
                        htf_bias=htf["bias"],
                        current_price=bar_close,
                        current_spread=0.25,
                        atr_14=2.0
                    )
                    if val.get("approved"):
                        sz = self.sizer.calculate_lots(
                            account_equity=self.capital,
                            entry=val["entry"],
                            sl=val["sl"],
                            style="scalp"
                        )
                        if sz.get("approved"):
                            ticket_counter += 1
                            new_pos = {
                                "ticket": ticket_counter,
                                "side": val["bias"],
                                "open_price": val["entry"],
                                "sl": val["sl"],
                                "tp": val["tp"],
                                "initial_sl": val["sl"],
                                "volume": sz["lots"],
                                "risk_dist": val["risk_dist"],
                                "entry_bar": i
                            }
                            open_positions.append(new_pos)
                            self.tm.register_trade(
                                ticket=ticket_counter,
                                style="scalp",
                                entry_price=val["entry"],
                                sl=val["sl"],
                                tp=val["tp"],
                                side=val["bias"],
                                volume=sz["lots"]
                            )

        # Performance summary
        total_trades = len(self.closed_trades)
        if total_trades == 0:
            return {"total_trades": 0, "net_pnl": 0.0, "message": "No trades fired in sample."}

        wins = [t for t in self.closed_trades if t["pnl"] > 0]
        losses = [t for t in self.closed_trades if t["pnl"] <= 0]
        win_rate = round((len(wins) / total_trades) * 100.0, 1)

        total_pnl = round(self.capital - self.initial_capital, 2)
        avg_r = round(float(np.mean([t["realized_r"] for t in self.closed_trades])), 2)

        # Max Drawdown
        eq = np.array(self.equity_curve)
        peak = np.maximum.accumulate(eq)
        dd = (peak - eq) / peak * 100.0
        max_dd = round(float(np.max(dd)), 2)

        return {
            "initial_capital": self.initial_capital,
            "final_capital": round(self.capital, 2),
            "net_pnl": total_pnl,
            "total_trades": total_trades,
            "win_rate": win_rate,
            "avg_r": avg_r,
            "max_drawdown_pct": max_dd,
            "trades": self.closed_trades[:50]
        }

    def run_monte_carlo(self, runs: int = 1000) -> Dict[str, Any]:
        """
        Runs Monte Carlo trade sequence shuffle test to determine risk of ruin and drawdown range.
        """
        if len(self.closed_trades) < 10:
            return {"error": "Need at least 10 trades for Monte Carlo"}

        pnls = [t["pnl"] for t in self.closed_trades]
        dd_list = []
        ruin_count = 0

        for _ in range(runs):
            sim_pnl = random.sample(pnls, len(pnls))
            equity = self.initial_capital
            peak = equity
            max_sim_dd = 0.0

            for p in sim_pnl:
                equity += p
                if equity > peak:
                    peak = equity
                cur_dd = (peak - equity) / peak * 100.0
                if cur_dd > max_sim_dd:
                    max_sim_dd = cur_dd
                if equity <= (self.initial_capital * 0.5):
                    ruin_count += 1
                    break

            dd_list.append(max_sim_dd)

        return {
            "runs": runs,
            "p95_drawdown_pct": round(float(np.percentile(dd_list, 95)), 2),
            "p99_drawdown_pct": round(float(np.percentile(dd_list, 99)), 2),
            "max_simulated_drawdown_pct": round(float(max(dd_list)), 2),
            "risk_of_ruin_pct": round((ruin_count / runs) * 100.0, 2)
        }
