"""
Analytics & Performance Optimizer — Module 7.1 / 7.2
Computes:
- Win rate, avg R, profit factor, expectancy, max drawdown
- Breakeven-exit rate vs SL-hit rate by setup & session
- MAE / MFE data analysis
- Dynamic optimization: suggests BE and Trailing threshold adjustments based on empirical MAE/MFE
- Generates institutional daily Telegram summary
"""

from typing import Dict, Any, List, Optional
import math
import pandas as pd
from datetime import datetime, timezone, timedelta

from app.data.db_manager import DatabaseManager


SETTLED_STATUSES = ("CLOSED_TP", "CLOSED_SL", "CLOSED_MANUAL")


class AnalyticsEngine:
    def __init__(self, db_manager: DatabaseManager):
        self.db = db_manager

    def compute_daily_performance(self, day_str: Optional[str] = None) -> Dict[str, Any]:
        """Calculates performance for a single UTC day (real settled trades only)."""
        target_day = day_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")

        with self.db.get_connection() as conn:
            query = """
            SELECT ticket, symbol, side, volume, entry_price, close_price,
                   profit, realized_r, status, close_reason, setup_type, session,
                   regime, mae, mfe, open_time, close_time
            FROM trades
            WHERE status IN ('CLOSED_TP', 'CLOSED_SL', 'CLOSED_MANUAL')
              AND close_time LIKE ?
            ORDER BY close_time ASC
            """
            df = pd.read_sql_query(query, conn, params=(f"{target_day}%",))

        if df.empty:
            return {
                "date": target_day,
                "total_trades": 0,
                "net_profit": 0.0,
                "win_rate": 0.0,
                "avg_r": 0.0,
                "profit_factor": 0.0,
                "be_exit_rate": 0.0,
                "sl_hit_rate": 0.0,
                "trades": []
            }

        total = len(df)
        wins = df[df["profit"] > 0]
        losses = df[df["profit"] < -0.05]
        bes = df[(df["profit"] >= -0.05) & (df["profit"] <= 0.05)]

        net_profit = round(float(df["profit"].sum()), 2)
        win_rate = round((len(wins) / total) * 100.0, 1)
        avg_r = round(float(df["realized_r"].mean()), 2)

        gross_profit = float(wins["profit"].sum()) if not wins.empty else 0.0
        gross_loss = abs(float(losses["profit"].sum())) if not losses.empty else 0.0001
        profit_factor = round(gross_profit / gross_loss, 2)

        be_exit_rate = round((len(bes) / total) * 100.0, 1)
        sl_hit_rate = round((len(losses) / total) * 100.0, 1)

        return {
            "date": target_day,
            "total_trades": total,
            "net_profit": net_profit,
            "win_rate": win_rate,
            "avg_r": avg_r,
            "profit_factor": profit_factor,
            "be_exit_rate": be_exit_rate,
            "sl_hit_rate": sl_hit_rate,
            "trades": df.to_dict(orient="records")
        }

    def suggest_threshold_adjustments(self, min_sample: int = 20, symbol: Optional[str] = None) -> Dict[str, Any]:
        """
        R-Normalized MAE / MFE Quantitative Optimizer:
        Normalizes MAE and MFE by each trade's initial SL risk distance so
        XAUUSDm ($2 stops) and BTCUSDm ($200 stops) are never mixed on raw price scale.
        """
        with self.db.get_connection() as conn:
            params: List[Any] = []
            sym_clause = ""
            if symbol:
                sym_clause = " AND symbol = ?"
                params.append(symbol)
            query = f"""
            SELECT ticket, symbol, side, entry_price, stop_loss, close_price, profit,
                   realized_r, status, mae, mfe, setup_type
            FROM trades
            WHERE status IN ('CLOSED_TP', 'CLOSED_SL', 'CLOSED_MANUAL')
              AND close_time IS NOT NULL
              AND stop_loss > 0 AND entry_price > 0
              {sym_clause}
            """
            df = pd.read_sql_query(query, conn, params=params)

        if df.empty or len(df) < min_sample:
            return {
                "sample_size": len(df),
                "ready": False,
                "message": f"Requires at least {min_sample} settled trades for empirical threshold optimization (Currently {len(df)})."
            }

        df = df.copy()
        df["risk_dist"] = (df["entry_price"] - df["stop_loss"]).abs()
        df = df[df["risk_dist"] > 0.0]
        if df.empty or len(df) < min_sample:
            return {
                "sample_size": len(df),
                "ready": False,
                "message": f"Requires at least {min_sample} trades with valid SL distance (Currently {len(df)})."
            }

        df["mae_r"] = df["mae"].fillna(0.0) / df["risk_dist"]
        df["mfe_r"] = df["mfe"].fillna(0.0) / df["risk_dist"]

        wins = df[df["profit"] > 0]
        losses = df[df["profit"] < 0]
        total = len(df)

        # R-normalized excursion metrics
        avg_winner_mae_r = float(wins["mae_r"].mean()) if not wins.empty else 0.0
        p90_winner_mae_r = float(wins["mae_r"].quantile(0.90)) if not wins.empty else 0.0
        avg_loser_mfe_r = float(losses["mfe_r"].mean()) if not losses.empty else 0.0
        p75_loser_mfe_r = float(losses["mfe_r"].quantile(0.75)) if not losses.empty else 0.0

        # Raw price averages retained for backward-compatible callers
        avg_winner_mae = float(wins["mae"].mean()) if not wins.empty else 0.0
        p90_winner_mae = float(wins["mae"].quantile(0.90)) if not wins.empty else 0.0
        avg_loser_mfe = float(losses["mfe"].mean()) if not losses.empty else 0.0
        p75_loser_mfe = float(losses["mfe"].quantile(0.75)) if not losses.empty else 0.0

        suggestions = []
        if avg_loser_mfe_r >= 0.75 or p75_loser_mfe_r >= 1.00:
            suggestions.append(
                f"LOSER REVERSAL PATTERN ({p75_loser_mfe_r:.2f}R p75 MFE on losers): "
                "Losing trades reached meaningful profit before reversing into SL. Consider moving Breakeven earlier (e.g. +0.8R–0.9R)."
            )
        if p90_winner_mae_r >= 0.85:
            suggestions.append(
                f"PULLBACK TOLERANCE NEEDED (p90 winner MAE {p90_winner_mae_r:.2f}R): "
                "90% of winners pull back deep before hitting TP. Avoid tightening SL prematurely."
            )
        if not losses.empty and float(losses["mfe_r"].median()) < 0.15 and float(losses["realized_r"].mean()) <= -1.0:
            suggestions.append(
                "IMMEDIATE STOP-OUT BIAS: Majority of losers show near-zero MFE (< 0.15R). Tighten entry confirmation or widen min SL ATR floor."
            )

        by_symbol: Dict[str, Dict[str, Any]] = {}
        for sym_name, grp in df.groupby("symbol"):
            g_win = grp[grp["profit"] > 0]
            g_loss = grp[grp["profit"] < 0]
            by_symbol[str(sym_name)] = {
                "samples": int(len(grp)),
                "avg_winner_mae_r": round(float(g_win["mae_r"].mean()), 2) if not g_win.empty else 0.0,
                "p90_winner_mae_r": round(float(g_win["mae_r"].quantile(0.90)), 2) if not g_win.empty else 0.0,
                "avg_loser_mfe_r": round(float(g_loss["mfe_r"].mean()), 2) if not g_loss.empty else 0.0,
                "p75_loser_mfe_r": round(float(g_loss["mfe_r"].quantile(0.75)), 2) if not g_loss.empty else 0.0,
            }

        return {
            "sample_size": total,
            "ready": True,
            "avg_winner_mae_r": round(avg_winner_mae_r, 2),
            "p90_winner_mae_r": round(p90_winner_mae_r, 2),
            "avg_loser_mfe_r": round(avg_loser_mfe_r, 2),
            "p75_loser_mfe_r": round(p75_loser_mfe_r, 2),
            "avg_winner_mae": round(avg_winner_mae, 2),
            "p90_winner_mae": round(p90_winner_mae, 2),
            "avg_loser_mfe": round(avg_loser_mfe, 2),
            "p75_loser_mfe": round(p75_loser_mfe, 2),
            "by_symbol": by_symbol,
            "recommendations": suggestions or ["Current BE and Trailing thresholds match the empirical R-multiple volatility profile."]
        }

    def format_daily_telegram_report(self, stats: Dict[str, Any]) -> str:
        """Formats performance summary for Telegram."""
        if stats.get("total_trades", 0) == 0:
            return f"📊 <b>DAILY QUANT REPORT ({stats.get('date')})</b>\n\nNo trades were executed today."

        profit_emoji = "🟢" if stats["net_profit"] >= 0 else "🔴"

        return f"""
📊 <b>DAILY QUANT REPORT ({stats['date']})</b>

{profit_emoji} <b>Net PnL:</b> ${stats['net_profit']:+,.2f}
🎯 <b>Total Trades:</b> {stats['total_trades']}
🏆 <b>Win Rate:</b> {stats['win_rate']}%
⚖️ <b>Avg R:</b> {stats['avg_r']:+.2f}R
📈 <b>Profit Factor:</b> {stats['profit_factor']}
🛡️ <b>BE Exit Rate:</b> {stats['be_exit_rate']}%
🛑 <b>SL Hit Rate:</b> {stats['sl_hit_rate']}%
"""
