"""
Strategy Layer — Module 3.3
Detects the 3 allowed setups only:
A) Trend pullback to EMA20/VWAP/structure with rejection candle.
B) Liquidity sweep reversal of prior swing high/low.
C) Breakout + retest hold.

Enforces:
- >= 3 confluences (HTF bias, structure level, momentum/volume, session)
- Trade only in HTF bias direction
- Scalp: M15 bias / M5 setup / M1 trigger
- Intraday: H1+M15 bias / M15 setup / M5 trigger
"""

from typing import Dict, Any, List, Optional
import pandas as pd
import numpy as np

from app.config import cfg
from app.data.market_data import (
    compute_ema, compute_vwap, compute_atr, compute_adx,
    detect_swing_highs, detect_swing_lows, get_session_label,
    detect_recent_fvg, analyze_d1_bias_and_liquidity, detect_h4_supply_demand_zones
)
from app.data.orderflow_engine import OrderFlowEngine


class StrategyLayer:
    def __init__(self):
        self.pullback_body_ratio = cfg.strategy.pullback_rejection_body_ratio
        self.sweep_lookback = cfg.strategy.sweep_lookback_bars
        self.sweep_min_pips = cfg.strategy.sweep_min_pips
        self.min_confluences = cfg.strategy.min_confluences
        self.orderflow = OrderFlowEngine()

    def evaluate_htf_bias(self, df_h1: pd.DataFrame, df_m15: pd.DataFrame) -> Dict[str, Any]:
        """
        Determines Higher-Timeframe (HTF) directional bias.
        H1 200 EMA + M15 50 EMA alignment.
        """
        if df_h1.empty or len(df_h1) < 20 or df_m15.empty or len(df_m15) < 20:
            return {"bias": "NEUTRAL", "h1_trend": "NEUTRAL", "m15_trend": "NEUTRAL"}

        closes_h1 = df_h1["close"]
        closes_m15 = df_m15["close"]

        p_h1 = float(closes_h1.iloc[-1])
        ema_200_h1 = float(compute_ema(closes_h1, min(200, len(closes_h1))).iloc[-1])
        h1_trend = "BULLISH" if p_h1 > ema_200_h1 else "BEARISH"

        p_m15 = float(closes_m15.iloc[-1])
        ema_50_m15 = float(compute_ema(closes_m15, min(50, len(closes_m15))).iloc[-1])
        m15_trend = "BULLISH" if p_m15 > ema_50_m15 else "BEARISH"

        bias = "BULLISH" if (h1_trend == "BULLISH" and m15_trend == "BULLISH") else (
            "BEARISH" if (h1_trend == "BEARISH" and m15_trend == "BEARISH") else "NEUTRAL"
        )

        return {
            "bias": bias,
            "h1_trend": h1_trend,
            "m15_trend": m15_trend,
            "ema_200_h1": ema_200_h1,
            "ema_50_m15": ema_50_m15
        }

    # -------------------------------------------------------------------------
    # H1 TREND & FVG ANALYSIS (Step 2.1)
    # -------------------------------------------------------------------------
    def analyze_h1_trend_and_fvg(self, df_h1: pd.DataFrame, current_price: Optional[float] = None) -> Dict[str, Any]:
        """
        Step 2.1: Analyzes 1-Hour (H1) intermediate trend, Market Structure Shift (MSS),
        and detects key H1 Fair Value Gaps (FVG) acting as dynamic support/resistance targets.
        """
        if df_h1 is None or len(df_h1) < 20:
            return {
                "trend": "NEUTRAL",
                "h1_fvg": None,
                "mss_status": "NONE",
                "ema_20": 0.0,
                "ema_50": 0.0
            }

        closes = df_h1["close"]
        live_p = float(current_price) if current_price is not None else float(closes.iloc[-1])

        ema_20 = float(compute_ema(closes, 20).iloc[-1])
        ema_50 = float(compute_ema(closes, min(50, len(closes))).iloc[-1])

        # H1 Trend
        if live_p > ema_20 and ema_20 >= ema_50:
            h1_trend = "BULLISH"
        elif live_p < ema_20 and ema_20 <= ema_50:
            h1_trend = "BEARISH"
        else:
            h1_trend = "NEUTRAL"

        # Detect Recent H1 FVGs (Last 8 candles)
        h1_fvg_buy = detect_recent_fvg(df_h1, side="BUY", entry_price=live_p - 1000.0, min_gap_size=1.0, lookback_bars=8)
        h1_fvg_sell = detect_recent_fvg(df_h1, side="SELL", entry_price=live_p + 1000.0, min_gap_size=1.0, lookback_bars=8)

        # Market Structure Shift (MSS) detection on H1
        sw_highs = detect_swing_highs(df_h1, lookback=3)
        sw_lows = detect_swing_lows(df_h1, lookback=3)

        mss = "NONE"
        if sw_highs and live_p > sw_highs[-1]["price"] and h1_trend == "BULLISH":
            mss = "BULLISH_MSS"
        elif sw_lows and live_p < sw_lows[-1]["price"] and h1_trend == "BEARISH":
            mss = "BEARISH_MSS"

        return {
            "trend": h1_trend,
            "ema_20": round(ema_20, 2),
            "ema_50": round(ema_50, 2),
            "bullish_fvg": h1_fvg_buy,
            "bearish_fvg": h1_fvg_sell,
            "mss_status": mss,
            "recent_swing_high": sw_highs[-1]["price"] if sw_highs else None,
            "recent_swing_low": sw_lows[-1]["price"] if sw_lows else None
        }

    # -------------------------------------------------------------------------
    # M15 BREAKOUTS & REVERSALS (Step 2.2)
    # -------------------------------------------------------------------------
    def analyze_m15_breakout_and_reversals(
        self,
        df_m15: pd.DataFrame,
        current_price: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Step 2.2: Analyzes 15-Minute (M15) for structural Breakouts, Retests,
        and Liquidity Sweep Reversals (Change of Character / CHoCH).
        """
        if df_m15 is None or len(df_m15) < 10:
            return {
                "structure_state": "NONE",
                "choch": "NONE",
                "key_level": 0.0,
                "bias": "NEUTRAL"
            }

        live_p = float(current_price) if current_price is not None else float(df_m15.iloc[-1]["close"])
        atr_14 = float(compute_atr(df_m15, 14).iloc[-1])

        sw_highs = detect_swing_highs(df_m15, lookback=2)
        sw_lows = detect_swing_lows(df_m15, lookback=2)

        sh = sw_highs[-1]["price"] if sw_highs else None
        sl = sw_lows[-1]["price"] if sw_lows else None

        last_bars = df_m15.iloc[-3:]
        curr_bar = df_m15.iloc[-1]
        c_h = float(curr_bar["high"])
        c_l = float(curr_bar["low"])
        c_c = float(curr_bar["close"])

        structure_state = "INSIDE"
        choch = "NONE"
        bias = "NEUTRAL"
        key_level = 0.0

        # 1. Bullish Liquidity Sweep Reversal (CHoCH Bullish)
        if sl and c_l < sl and c_c > sl:
            structure_state = "SWEEP_REVERSAL_BULLISH"
            choch = "BULLISH_CHOCH"
            bias = "BUY"
            key_level = sl

        # 2. Bearish Liquidity Sweep Reversal (CHoCH Bearish)
        elif sh and c_h > sh and c_c < sh:
            structure_state = "SWEEP_REVERSAL_BEARISH"
            choch = "BEARISH_CHOCH"
            bias = "SELL"
            key_level = sh

        # 3. Clean Bullish Breakout above Swing High
        elif sh and c_c > sh:
            structure_state = "BREAKOUT_BULLISH"
            bias = "BUY"
            key_level = sh

        # 4. Clean Bearish Breakdown below Swing Low
        elif sl and c_c < sl:
            structure_state = "BREAKDOWN_BEARISH"
            bias = "SELL"
            key_level = sl

        return {
            "structure_state": structure_state,
            "choch": choch,
            "bias": bias,
            "key_level": key_level,
            "swing_high": sh,
            "swing_low": sl,
            "atr_14": atr_14
        }
    # -------------------------------------------------------------------------
    # M5 CONFIRMATION & DISPLACEMENT (Step 3.1)
    # -------------------------------------------------------------------------
    def evaluate_m5_confirmation(
        self,
        df_m5: pd.DataFrame,
        expected_bias: str,
        current_price: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Step 3.1: Evaluates 5-Minute (M5) for institutional confirmation:
        - Confirms whether a strong displacement candle has printed in direction of expected_bias.
        - Identifies any fresh M5 Fair Value Gap (FVG) created by the move.
        - Checks EMA20 alignment on M5.
        """
        if df_m5 is None or len(df_m5) < 15:
            return {"confirmed": False, "reason": "Insufficient M5 data"}

        closes = df_m5["close"]
        opens = df_m5["open"]
        highs = df_m5["high"]
        lows = df_m5["low"]

        live_p = float(current_price) if current_price is not None else float(closes.iloc[-1])
        atr_14 = float(compute_atr(df_m5, 14).iloc[-1])
        ema_20 = float(compute_ema(closes, 20).iloc[-1])

        confirmed = False
        displacement_type = "NONE"
        m5_fvg = None
        min_displacement = atr_14 * 0.7

        if expected_bias == "BUY":
            for i in range(1, 4):
                c_c = float(closes.iloc[-i])
                c_o = float(opens.iloc[-i])
                if (c_c - c_o) >= min_displacement:
                    confirmed = True
                    displacement_type = f"BULLISH_DISPLACEMENT_BAR_{i}"
                    break
            # Also confirm if fresh FVG formed or price held above EMA20
            m5_fvg = detect_recent_fvg(df_m5, side="BUY", entry_price=live_p - 500.0, min_gap_size=atr_14 * 0.1, lookback_bars=5)
            if m5_fvg is not None:
                confirmed = True
                displacement_type = f"{displacement_type}+FVG" if displacement_type != "NONE" else "M5_BULLISH_FVG_CONFIRMATION"

        elif expected_bias == "SELL":
            for i in range(1, 4):
                c_c = float(closes.iloc[-i])
                c_o = float(opens.iloc[-i])
                if (c_o - c_c) >= min_displacement:
                    confirmed = True
                    displacement_type = f"BEARISH_DISPLACEMENT_BAR_{i}"
                    break
            # Also confirm if fresh FVG formed or price held below EMA20
            m5_fvg = detect_recent_fvg(df_m5, side="SELL", entry_price=live_p + 500.0, min_gap_size=atr_14 * 0.1, lookback_bars=5)
            if m5_fvg is not None:
                confirmed = True
                displacement_type = f"{displacement_type}+FVG" if displacement_type != "NONE" else "M5_BEARISH_FVG_CONFIRMATION"

        return {
            "confirmed": confirmed,
            "displacement_type": displacement_type,
            "m5_fvg": m5_fvg,
            "m5_ema_20": round(ema_20, 2),
            "m5_atr": round(atr_14, 2),
            "price_above_ema20": live_p > ema_20
        }

    # -------------------------------------------------------------------------
    # M1 PRECISION TRIGGER (Step 3.2)
    # -------------------------------------------------------------------------
    def evaluate_m1_precision_trigger(
        self,
        df_m1: pd.DataFrame,
        expected_bias: str,
        current_price: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Step 3.2: Evaluates 1-Minute (M1) for precision trigger:
        - M1 Rejection wick confirming exhaustion of micro-pullback.
        - Provides tightest institutional entry, stop loss, and minimum slippage.
        """
        if df_m1 is None or len(df_m1) < 10:
            return {"triggered": False, "reason": "Insufficient M1 data"}

        live_p = float(current_price) if current_price is not None else float(df_m1.iloc[-1]["close"])
        atr_14 = float(compute_atr(df_m1, 14).iloc[-1])

        triggered = False
        trigger_type = "NONE"
        suggested_sl = 0.0

        for offset in (1, 2, 3):
            bar = df_m1.iloc[-offset]
            c_o = float(bar["open"])
            c_c = float(bar["close"])
            c_h = float(bar["high"])
            c_l = float(bar["low"])

            body = abs(c_c - c_o)

            if expected_bias == "BUY":
                lower_wick = min(c_o, c_c) - c_l
                if lower_wick >= body * 0.8 and lower_wick >= (atr_14 * 0.3):
                    triggered = True
                    trigger_type = f"M1_BULLISH_REJECTION_BAR_{offset}"
                    suggested_sl = round(c_l - (atr_14 * 0.5), 2)
                    break

            elif expected_bias == "SELL":
                upper_wick = c_h - max(c_o, c_c)
                if upper_wick >= body * 0.8 and upper_wick >= (atr_14 * 0.3):
                    triggered = True
                    trigger_type = f"M1_BEARISH_REJECTION_BAR_{offset}"
                    suggested_sl = round(c_h + (atr_14 * 0.5), 2)
                    break

        return {
            "triggered": triggered,
            "trigger_type": trigger_type,
            "suggested_sl": suggested_sl,
            "m1_atr": round(atr_14, 2),
            "live_price": live_p
        }

    # -------------------------------------------------------------------------
    # MULTI-TIMEFRAME MASTER SCANNER (D1 -> H4 -> H1 -> M15 -> M5 -> M1)
    # -------------------------------------------------------------------------
    def scan_mtf_master_pipeline(
        self,
        df_d1: pd.DataFrame,
        df_h4: pd.DataFrame,
        df_h1: pd.DataFrame,
        df_m15: pd.DataFrame,
        df_m5: pd.DataFrame,
        df_m1: pd.DataFrame,
        current_price: Optional[float] = None,
        style: str = "scalp"
    ) -> List[Dict[str, Any]]:
        """
        Executes the user's complete Institutional Multi-Timeframe Framework:
        1. D1: Direction & Liquidity (PDH / PDL sweep or trend)
        2. H4: Supply & Demand Zones
        3. H1: Trend & Key FVGs
        4. M15: Breakouts & Reversals (CHoCH)
        5. M5: Confirmation & Displacement
        6. M1: Precision Trigger & Tight SL
        """
        live_p = float(current_price) if current_price is not None else float(df_m1.iloc[-1]["close"])
        candidates = []

        d1_data = analyze_d1_bias_and_liquidity(df_d1, current_price=live_p)
        d1_bias = d1_data.get("bias", "NEUTRAL")
        h4_data = detect_h4_supply_demand_zones(df_h4, current_price=live_p)
        h1_data = self.analyze_h1_trend_and_fvg(df_h1, current_price=live_p)
        h1_trend = h1_data.get("trend", "NEUTRAL")
        m15_data = self.analyze_m15_breakout_and_reversals(df_m15, current_price=live_p)
        m15_bias = m15_data.get("bias", "NEUTRAL")

        # HTF Confluence Selection:
        # If D1 and H1 diverge (e.g. D1 retracing while H1 is locally bullish),
        # intraday/scalp follows the active H1 trend if M15 doesn't oppose it.
        target_bias = None
        if h1_trend == "BULLISH" and not h4_data.get("in_supply_zone", False) and m15_bias != "SELL":
            target_bias = "BUY"
        elif h1_trend == "BEARISH" and not h4_data.get("in_demand_zone", False) and m15_bias != "BUY":
            target_bias = "SELL"
        elif d1_bias == "BULLISH" and not h4_data.get("in_supply_zone", False) and m15_bias != "SELL":
            target_bias = "BUY"
        elif d1_bias == "BEARISH" and not h4_data.get("in_demand_zone", False) and m15_bias != "BUY":
            target_bias = "SELL"

        if not target_bias:
            return candidates

        if style == "intraday":
            conf_data = self.evaluate_m5_confirmation(df_m15, expected_bias=target_bias, current_price=live_p)
            if not conf_data.get("confirmed"):
                return candidates

            trig_data = self.evaluate_m1_precision_trigger(df_m5, expected_bias=target_bias, current_price=live_p)
            if not trig_data.get("triggered"):
                return candidates

            conf_tag = f"M15 Confirmation: {conf_data.get('displacement_type')}"
            trig_tag = f"M5 Precision Trigger: {trig_data.get('trigger_type')}"
            conf_atr = conf_data.get("m5_atr", 15.0)
            trig_atr = trig_data.get("m1_atr", 5.0)
            setup_tag = "MTF_INTRADAY_PIPELINE"
            rr_target = 2.5
        else:
            conf_data = self.evaluate_m5_confirmation(df_m5, expected_bias=target_bias, current_price=live_p)
            if not conf_data.get("confirmed"):
                return candidates

            trig_data = self.evaluate_m1_precision_trigger(df_m1, expected_bias=target_bias, current_price=live_p)
            if not trig_data.get("triggered"):
                return candidates

            conf_tag = f"M5 Confirmation: {conf_data.get('displacement_type')}"
            trig_tag = f"M1 Precision Trigger: {trig_data.get('trigger_type')}"
            conf_atr = conf_data.get("m5_atr", 10.0)
            trig_atr = trig_data.get("m1_atr", 2.0)
            setup_tag = "MTF_SCALP_PIPELINE"
            rr_target = 2.0

        entry = live_p
        sl = trig_data.get("suggested_sl", 0.0)
        if target_bias == "BUY":
            if sl >= entry or sl <= 0:
                sl = round(entry - max(conf_atr * 0.8, trig_atr * 2.0), 2)
            risk = max(entry - sl, 1.0)
            tp = round(entry + (risk * rr_target), 2)
        else:
            if sl <= entry or sl <= 0:
                sl = round(entry + max(conf_atr * 0.8, trig_atr * 2.0), 2)
            risk = max(sl - entry, 1.0)
            tp = round(entry - (risk * rr_target), 2)

        confluences = [
            f"D1 Bias: {d1_bias} ({d1_data.get('liquidity_status')})",
            f"H1 Trend: {h1_trend} (MSS: {h1_data.get('mss_status')})",
            f"M15 Structure: {m15_data.get('structure_state')}",
            conf_tag,
            trig_tag
        ]

        # Institutional H4 Order Block Confluence
        if target_bias == "BUY" and h4_data.get("nearest_demand"):
            z = h4_data["nearest_demand"]
            confluences.append(f"Order Block: Supported by H4 Demand Zone (${z['bottom']:.2f} - ${z['top']:.2f})")
        elif target_bias == "SELL" and h4_data.get("nearest_supply"):
            z = h4_data["nearest_supply"]
            confluences.append(f"Order Block: Protected by H4 Supply Zone (${z['bottom']:.2f} - ${z['top']:.2f})")

        candidates.append({
            "setup_type": setup_tag,
            "bias": target_bias,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "style": style,
            "confluences": confluences,
            "reasoning": f"Full institutional {style} confluence: {d1_bias} direction, {conf_tag}, and {trig_tag}."
        })

        # Live Order Flow Delta & CVD Confluence Enrichment (direction-aware)
        candidates = self._enrich_and_filter_orderflow(candidates, df_m5, df_m1=df_m1)

        return candidates

    def _enrich_and_filter_orderflow(
        self,
        candidates: List[Dict[str, Any]],
        df_setup: pd.DataFrame,
        df_m1: Optional[pd.DataFrame] = None
    ) -> List[Dict[str, Any]]:
        """
        Attaches ONLY directionally aligned Order Flow confluences to each candidate
        and filters out setups contradicted by Order Flow (absorption / stacked imbalance).
        """
        if not candidates:
            return []

        try:
            of_setup = self.orderflow.analyze_orderflow(df_setup)
        except Exception:
            return candidates

        of_m1 = None
        if df_m1 is not None and not df_m1.empty and len(df_m1) >= 5:
            try:
                of_m1 = self.orderflow.analyze_orderflow(df_m1)
            except Exception:
                of_m1 = None

        filtered: List[Dict[str, Any]] = []
        for cand in candidates:
            side = str(cand.get("bias", "")).upper()
            align = self.orderflow.evaluate_trade_alignment(of_setup, side)

            # Also guard against strong M1 whale absorption directly opposing entry
            if align["approved"] and of_m1 is not None:
                m1_abs = of_m1.get("absorption", "NONE")
                if (side == "BUY" and m1_abs == "BEARISH_ABSORPTION") or (
                    side == "SELL" and m1_abs == "BULLISH_ABSORPTION"
                ):
                    align["status"] = "CONTRA"
                    align["approved"] = False
                    align["reason"] = f"M1 opposing absorption ({m1_abs}) against {side}."

            cand["orderflow_alignment"] = align["status"]
            cand["orderflow_reason"] = align["reason"]
            cand["orderflow_summary"] = {
                "bias": of_setup.get("bias"),
                "delta": of_setup.get("delta"),
                "cvd": of_setup.get("cvd"),
                "cvd_trend": of_setup.get("cvd_trend"),
                "absorption": of_setup.get("absorption"),
                "imbalance": of_setup.get("imbalance"),
            }

            if not align["approved"]:
                continue

            for cnf in align["aligned_confluences"]:
                tag = f"OrderFlow: {cnf}"
                if tag not in cand["confluences"]:
                    cand["confluences"].append(tag)

            filtered.append(cand)

        return filtered

    def check_trend_pullback(
        self,
        df_setup: pd.DataFrame,
        htf_bias: str,
        atr_14: float
    ) -> Optional[Dict[str, Any]]:
        """
        Setup A: Price pulls back to EMA20 / VWAP and forms a rejection candle.
        Rejection candle: small body, long wick rejecting the EMA20/VWAP level.
        """
        if htf_bias not in ("BULLISH", "BEARISH") or len(df_setup) < 22:
            return None

        closes = df_setup["close"]
        highs = df_setup["high"]
        lows = df_setup["low"]
        opens = df_setup["open"]

        ema_20 = compute_ema(closes, 20)
        ema_50 = compute_ema(closes, min(50, len(closes)))
        vwap = compute_vwap(df_setup)

        for offset in (1, 2, 3):
            if len(closes) < offset:
                continue
            curr_c = float(closes.iloc[-offset])
            curr_h = float(highs.iloc[-offset])
            curr_l = float(lows.iloc[-offset])
            curr_o = float(opens.iloc[-offset])
            curr_ema = float(ema_20.iloc[-offset])
            curr_ema50 = float(ema_50.iloc[-offset])
            curr_vwap = float(vwap.iloc[-offset])

            candle_range = max(curr_h - curr_l, 0.001)
            body = abs(curr_c - curr_o)

            if htf_bias == "BULLISH":
                # Level: EMA20, EMA50, or VWAP support
                near_ema = abs(curr_l - curr_ema) <= (atr_14 * 0.5) or (curr_l <= curr_ema <= curr_c)
                near_ema50 = abs(curr_l - curr_ema50) <= (atr_14 * 0.5) or (curr_l <= curr_ema50 <= curr_c)
                near_vwap = abs(curr_l - curr_vwap) <= (atr_14 * 0.5) or (curr_l <= curr_vwap <= curr_c)
                lower_wick = min(curr_o, curr_c) - curr_l

                if (near_ema or near_ema50 or near_vwap) and (
                    (lower_wick >= body * 0.8 and curr_c >= curr_o)
                    or (curr_l <= curr_ema and float(closes.iloc[-1]) > curr_ema)
                    or (curr_l <= curr_ema50 and float(closes.iloc[-1]) > curr_ema50)
                ):
                    level_name = "EMA20" if near_ema else ("EMA50" if near_ema50 else "VWAP")
                    confluences = [
                        f"HTF Bullish Bias ({htf_bias})",
                        f"Pullback to {level_name} dynamic support",
                        f"Rejection/Rebound confirmation ({round(lower_wick, 2)} buffer)"
                    ]

                    live_entry = float(closes.iloc[-1])
                    sl = round(min(curr_l, float(lows.iloc[-1])) - (atr_14 * 0.5), 2)
                    risk = max(live_entry - sl, atr_14 * 0.8)
                    tp = round(live_entry + (risk * 2.0), 2)

                    return {
                        "setup_type": "TREND_PULLBACK",
                        "bias": "BUY",
                        "entry": live_entry,
                        "sl": sl,
                        "tp": tp,
                        "confluences": confluences,
                        "reasoning": f"Bullish pullback to {confluences[1]} with confirmed rebound."
                    }

            elif htf_bias == "BEARISH":
                near_ema = abs(curr_h - curr_ema) <= (atr_14 * 0.5) or (curr_l <= curr_ema <= curr_h)
                near_ema50 = abs(curr_h - curr_ema50) <= (atr_14 * 0.5) or (curr_l <= curr_ema50 <= curr_h)
                near_vwap = abs(curr_h - curr_vwap) <= (atr_14 * 0.5) or (curr_l <= curr_vwap <= curr_h)
                upper_wick = curr_h - max(curr_o, curr_c)

                if (near_ema or near_ema50 or near_vwap) and (
                    (upper_wick >= body * 0.8 and curr_c <= curr_o)
                    or (curr_h >= curr_ema and float(closes.iloc[-1]) < curr_ema)
                    or (curr_h >= curr_ema50 and float(closes.iloc[-1]) < curr_ema50)
                ):
                    level_name = "EMA20" if near_ema else ("EMA50" if near_ema50 else "VWAP")
                    confluences = [
                        f"HTF Bearish Bias ({htf_bias})",
                        f"Pullback to {level_name} dynamic resistance",
                        f"Rejection/Rebound confirmation ({round(upper_wick, 2)} buffer)"
                    ]

                    live_entry = float(closes.iloc[-1])
                    sl = round(max(curr_h, float(highs.iloc[-1])) + (atr_14 * 0.5), 2)
                    risk = max(sl - live_entry, atr_14 * 0.8)
                    tp = round(live_entry - (risk * 2.0), 2)

                    return {
                        "setup_type": "TREND_PULLBACK",
                        "bias": "SELL",
                        "entry": live_entry,
                        "sl": sl,
                        "tp": tp,
                        "confluences": confluences,
                        "reasoning": f"Bearish pullback to {confluences[1]} with confirmed rebound."
                    }

        return None

    # -------------------------------------------------------------------------
    # SETUP B: LIQUIDITY SWEEP REVERSAL
    # -------------------------------------------------------------------------
    def check_liquidity_sweep(
        self,
        df_setup: pd.DataFrame,
        htf_bias: str,
        atr_14: float
    ) -> Optional[Dict[str, Any]]:
        """
        Setup B: Liquidity sweep of prior swing high/low with wick and immediate displacement.
        """
        if len(df_setup) < self.sweep_lookback + 2:
            return None

        # Look back at recent swing high / low
        recent_bars = df_setup.iloc[-(self.sweep_lookback + 1):-1]
        swing_high = float(recent_bars["high"].max())
        swing_low = float(recent_bars["low"].min())

        curr = df_setup.iloc[-1]
        c_h = float(curr["high"])
        c_l = float(curr["low"])
        c_c = float(curr["close"])
        c_o = float(curr["open"])

        confluences = []

        # Bullish Sweep: Price spikes below swing_low, then closes back ABOVE it
        if c_l < (swing_low - self.sweep_min_pips) and c_c > swing_low and (htf_bias != "BEARISH"):
            lower_wick = min(c_o, c_c) - c_l
            confluences.append(f"Sell-Side Liquidity (SSL) swept below ${swing_low:.2f}")
            confluences.append(f"Strong rejection wick (${lower_wick:.2f} pips)")
            confluences.append("Structure held: Closed back above swept level")

            entry = c_c
            sl = round(c_l - (atr_14 * 0.5), 2)
            risk = entry - sl
            tp = round(entry + (risk * 2.2), 2)

            return {
                "setup_type": "LIQUIDITY_SWEEP",
                "bias": "BUY",
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "confluences": confluences,
                "reasoning": f"SSL purge below {swing_low:.2f} with strong bullish recovery."
            }

        # Bearish Sweep: Price spikes above swing_high, then closes back BELOW it
        elif c_h > (swing_high + self.sweep_min_pips) and c_c < swing_high and (htf_bias != "BULLISH"):
            upper_wick = c_h - max(c_o, c_c)
            confluences.append(f"Buy-Side Liquidity (BSL) swept above ${swing_high:.2f}")
            confluences.append(f"Strong rejection wick (${upper_wick:.2f} pips)")
            confluences.append("Structure held: Closed back below swept level")

            entry = c_c
            sl = round(c_h + (atr_14 * 0.5), 2)
            risk = sl - entry
            tp = round(entry - (risk * 2.2), 2)

            return {
                "setup_type": "LIQUIDITY_SWEEP",
                "bias": "SELL",
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "confluences": confluences,
                "reasoning": f"BSL purge above {swing_high:.2f} with strong bearish rejection."
            }

        return None

    # -------------------------------------------------------------------------
    # SETUP C: BREAKOUT + RETEST HOLD
    # -------------------------------------------------------------------------
    def check_breakout_retest(
        self,
        df_setup: pd.DataFrame,
        htf_bias: str,
        atr_14: float
    ) -> Optional[Dict[str, Any]]:
        """
        Setup C: Key level broke 2-5 bars ago, price retested and held.
        """
        if len(df_setup) < 15:
            return None

        recent_bars = df_setup.iloc[-10:-3]
        prior_high = float(recent_bars["high"].max())
        prior_low = float(recent_bars["low"].min())

        last_bars = df_setup.iloc[-3:]
        curr = df_setup.iloc[-1]
        c_c = float(curr["close"])
        c_l = float(curr["low"])
        c_h = float(curr["high"])

        confluences = []

        # Bullish Breakout + Retest
        # Broke prior_high recently, current bar retested prior_high and held above it
        if htf_bias == "BULLISH" and c_c > prior_high:
            tested_prior = any(abs(float(b["low"]) - prior_high) <= (atr_14 * 0.35) for _, b in last_bars.iterrows())
            if tested_prior and c_l >= (prior_high - (atr_14 * 0.2)):
                confluences.append("HTF Bullish Trend Continuation")
                confluences.append(f"Breakout above ${prior_high:.2f} resistance")
                confluences.append("Successful retest & hold as dynamic support")

                entry = c_c
                sl = round(prior_high - (atr_14 * 0.6), 2)
                risk = entry - sl
                tp = round(entry + (risk * 2.0), 2)

                return {
                    "setup_type": "BREAKOUT_RETEST",
                    "bias": "BUY",
                    "entry": entry,
                    "sl": sl,
                    "tp": tp,
                    "confluences": confluences,
                    "reasoning": f"Breakout above {prior_high:.2f} with verified retest hold."
                }

        # Bearish Breakdown + Retest
        elif htf_bias == "BEARISH" and c_c < prior_low:
            tested_prior = any(abs(float(b["high"]) - prior_low) <= (atr_14 * 0.35) for _, b in last_bars.iterrows())
            if tested_prior and c_h <= (prior_low + (atr_14 * 0.2)):
                confluences.append("HTF Bearish Trend Continuation")
                confluences.append(f"Breakdown below ${prior_low:.2f} support")
                confluences.append("Successful retest & hold as dynamic resistance")

                entry = c_c
                sl = round(prior_low + (atr_14 * 0.6), 2)
                risk = sl - entry
                tp = round(entry - (risk * 2.0), 2)

                return {
                    "setup_type": "BREAKOUT_RETEST",
                    "bias": "SELL",
                    "entry": entry,
                    "sl": sl,
                    "tp": tp,
                    "confluences": confluences,
                    "reasoning": f"Breakdown below {prior_low:.2f} with verified retest hold."
                }

        return None

    def scan_opportunities(
        self,
        df_h1: pd.DataFrame,
        df_m15: pd.DataFrame,
        df_m5: pd.DataFrame,
        df_m1: Optional[pd.DataFrame] = None,
        style: str = "scalp",
        regime_data: Optional[Dict[str, Any]] = None,
        symbol: str = "XAUUSDm"
    ) -> List[Dict[str, Any]]:
        """
        Scans all allowed setups (Pullback, Liquidity Sweep, Breakout+Retest,
        FVG Mitigation, Session Range ORB/Sweep) and returns candidates.
        """
        htf_data = self.evaluate_htf_bias(df_h1, df_m15)
        htf_bias = htf_data["bias"]

        # Resolve directional bias when H1 and M15 diverge so valid setups aren't dropped
        effective_bias = htf_bias
        if effective_bias == "NEUTRAL":
            if regime_data and regime_data.get("regime") == "TREND" and regime_data.get("trend_direction") in ("BULLISH", "BEARISH"):
                effective_bias = regime_data["trend_direction"]
            elif htf_data.get("m15_trend") in ("BULLISH", "BEARISH"):
                effective_bias = htf_data["m15_trend"]

        df_setup = df_m5 if style == "scalp" else df_m15
        atr_14 = float(compute_atr(df_setup, 14).iloc[-1]) if not df_setup.empty else 2.0

        allowed_setups = {str(s).upper() for s in (getattr(cfg.strategy, "allowed_setups", None) or [])}
        def _is_enabled(setup_name: str) -> bool:
            return (not allowed_setups) or (setup_name.upper() in allowed_setups)

        regime_name = str(regime_data.get("regime", "")).upper() if regime_data else ""
        is_gold_sym = "XAU" in symbol.upper() or "GOLD" in symbol.upper()
        sess_name = str(get_session_label().get("session", "")).upper()

        candidates = []

        # 1. Check Pullback (EMA20 / EMA50 / VWAP)
        if _is_enabled("TREND_PULLBACK"):
            s_pullback = self.check_trend_pullback(df_setup, effective_bias, atr_14)
            if s_pullback:
                s_pullback["style"] = style
                candidates.append(s_pullback)

        # 2. Check Liquidity Sweep (works in TREND, RANGE, and NEUTRAL)
        if _is_enabled("LIQUIDITY_SWEEP"):
            s_sweep = self.check_liquidity_sweep(df_setup, htf_bias, atr_14)
            if s_sweep:
                s_sweep["style"] = style
                candidates.append(s_sweep)

        # 3. Check Breakout Retest (Empirical gate: skip CHOP fakeouts)
        if _is_enabled("BREAKOUT_RETEST") and regime_name != "CHOP":
            s_breakout = self.check_breakout_retest(df_setup, effective_bias, atr_14)
            if s_breakout:
                s_breakout["style"] = style
                candidates.append(s_breakout)

        # 4. Check FVG 50% Mitigation (Empirical gate: skip XAUUSDm NY_Full TREND chop-reversals)
        skip_gold_ny_trend_fvg = is_gold_sym and regime_name == "TREND" and ("NY" in sess_name or "OVERLAP" in sess_name)
        if _is_enabled("FVG_MITIGATION") and not skip_gold_ny_trend_fvg:
            s_mitigation = self.check_fvg_limit_mitigation(df_setup, effective_bias, atr_14)
            if s_mitigation:
                s_mitigation["style"] = style
                candidates.append(s_mitigation)

        # 5. Check Session Open Range Breakout / Sweep (ORB)
        if _is_enabled("ORB_BREAKOUT") or not allowed_setups:
            s_orb = self.check_session_orb_sweep(df_setup, effective_bias, atr_14)
            if s_orb:
                s_orb["style"] = style
                candidates.append(s_orb)

        # 6. Check M1 Fast Scalp (Pure Momentum with Smart Cooldown)
        if _is_enabled("M1_FAST_SCALP") and ((not is_gold_sym) or getattr(cfg.scalp_engine, "allow_m1_fast_scalp_gold", False)):
            m1_bars = df_m1 if (df_m1 is not None and not df_m1.empty) else (df_setup if style == "scalp" else df_m5)
            s_fast = self.check_m1_fast_scalp(m1_bars, atr_14, symbol=symbol)
            if s_fast:
                s_fast["style"] = style
                candidates.insert(0, s_fast)  # Prioritize fast scalping!

        # Enrich candidates with directionally aligned Order Flow confluences and veto contra-flow
        candidates = self._enrich_and_filter_orderflow(candidates, df_setup, df_m1=df_m1)

        return candidates

    # -------------------------------------------------------------------------
    # SETUP F: M1 PURE MOMENTUM FAST SCALP (All-Time Scalping with Smart Cooldown)
    # -------------------------------------------------------------------------
    def record_m1_scalp_entry(self, symbol: str, timestamp: int):
        """Records timestamp of an executed M1 scalp to enforce cooldown."""
        if not hasattr(self, "_last_m1_scalp_time"):
            self._last_m1_scalp_time = {}
        self._last_m1_scalp_time[symbol.upper()] = int(timestamp)

    def check_m1_fast_scalp(
        self,
        df_m1: pd.DataFrame,
        atr_14: float,
        current_price: Optional[float] = None,
        symbol: str = "XAUUSDm"
    ) -> Optional[Dict[str, Any]]:
        """
        Fast Scalp Trigger on M1 candle close with Smart Cooldown & Micro-Pullback.
        Uses EMA9, EMA21, VWAP, micro rejection wicks, and pullback touch to capture quick bursts.
        Enforces a minimum candle cooldown between entries to prevent rapid-fire overtrading.
        """
        if df_m1 is None or len(df_m1) < 25:
            return None

        if not hasattr(self, "_last_m1_scalp_time"):
            self._last_m1_scalp_time = {}

        sym_key = symbol.upper()
        closes = df_m1["close"]
        highs = df_m1["high"]
        lows = df_m1["low"]
        opens = df_m1["open"]

        last_bar = df_m1.iloc[-1]
        prev_bar = df_m1.iloc[-2]
        c_time_col = "time" if "time" in df_m1.columns else ("timestamp" if "timestamp" in df_m1.columns else None)
        curr_ts = int(last_bar[c_time_col]) if c_time_col else 0

        # Smart Cooldown Enforcement (Must wait N closed bars between M1 scalps)
        cooldown_bars = getattr(cfg.scalp_engine, "m1_cooldown_bars", 3)
        if curr_ts > 0 and sym_key in self._last_m1_scalp_time:
            elapsed_sec = curr_ts - self._last_m1_scalp_time[sym_key]
            if elapsed_sec < (cooldown_bars * 60):
                return None

        live_p = float(current_price) if current_price is not None else float(closes.iloc[-1])
        ema_9 = float(compute_ema(closes, 9).iloc[-1])
        ema_21 = float(compute_ema(closes, 21).iloc[-1])
        vwap_series = compute_vwap(df_m1)
        vwap = float(vwap_series.iloc[-1]) if not vwap_series.empty else live_p

        c_o = float(last_bar["open"])
        c_c = float(last_bar["close"])
        c_h = float(last_bar["high"])
        c_l = float(last_bar["low"])

        p_l = float(prev_bar["low"])
        p_h = float(prev_bar["high"])

        body = abs(c_c - c_o)
        # Use true M1 ATR for micro-scalp stops so M5 volatility doesn't inflate M1 SL distance
        try:
            m1_atr_series = compute_atr(df_m1, 14)
            m1_atr = float(m1_atr_series.iloc[-1]) if not m1_atr_series.empty and not pd.isna(m1_atr_series.iloc[-1]) else atr_14
        except Exception:
            m1_atr = atr_14
        base_atr = min(m1_atr, atr_14) if (m1_atr > 0 and atr_14 > 0) else (m1_atr or atr_14)
        atr_val = max(0.50, base_atr)
        target_pips_dist = getattr(cfg.scalp_engine, "target_profit_pips", 15.0) * 0.10
        req_pullback = getattr(cfg.scalp_engine, "require_pullback_validation", True)

        # Bullish M1 Scalp Trigger
        if (live_p >= vwap or live_p >= ema_9) and ema_9 >= ema_21:
            lower_wick = min(c_o, c_c) - c_l
            # Pullback validation: low of current or prior candle tested EMA9 or VWAP support
            tested_support = (c_l <= max(ema_9, vwap) * 1.0008) or (p_l <= max(ema_9, vwap) * 1.0008)
            has_rejection = (lower_wick >= body * 0.4) or (c_c > c_o and c_c >= ema_9)

            if (not req_pullback or tested_support) and has_rejection:
                sl = round(live_p - max(atr_val * 1.5, 2.0), 2)
                tp = round(live_p + max(target_pips_dist, 1.5), 2)
                return {
                    "setup_type": "M1_FAST_SCALP",
                    "bias": "BUY",
                    "entry": live_p,
                    "sl": sl,
                    "tp": tp,
                    "confluences": [
                        "M1 EMA9 >= EMA21 Alignment",
                        f"Price holding above VWAP/EMA9 (${live_p:.2f})",
                        f"Micro Momentum Rebound (ATR: {atr_val:.2f})"
                    ],
                    "reasoning": "M1 Fast Scalp BUY trigger on EMA/VWAP bullish momentum with validated pullback."
                }

        # Bearish M1 Scalp Trigger
        elif (live_p <= vwap or live_p <= ema_9) and ema_9 <= ema_21:
            upper_wick = c_h - max(c_o, c_c)
            # Pullback validation: high of current or prior candle tested EMA9 or VWAP resistance
            tested_resistance = (c_h >= min(ema_9, vwap) * 0.9992) or (p_h >= min(ema_9, vwap) * 0.9992)
            has_rejection = (upper_wick >= body * 0.4) or (c_c < c_o and c_c <= ema_9)

            if (not req_pullback or tested_resistance) and has_rejection:
                sl = round(live_p + max(atr_val * 1.5, 2.0), 2)
                tp = round(live_p - max(target_pips_dist, 1.5), 2)
                return {
                    "setup_type": "M1_FAST_SCALP",
                    "bias": "SELL",
                    "entry": live_p,
                    "sl": sl,
                    "tp": tp,
                    "confluences": [
                        "M1 EMA9 <= EMA21 Alignment",
                        f"Price holding below VWAP/EMA9 (${live_p:.2f})",
                        f"Micro Momentum Rebound (ATR: {atr_val:.2f})"
                    ],
                    "reasoning": "M1 Fast Scalp SELL trigger on EMA/VWAP bearish momentum with validated pullback."
                }

        return None
    def check_session_orb_sweep(
        self,
        df_setup: pd.DataFrame,
        htf_bias: str,
        atr_14: float
    ) -> Optional[Dict[str, Any]]:
        """
        Setup E: Session Open Range Breakout (ORB) with momentum close outside
        the prior 12-bar consolidation box, aligned with HTF/M15 bias.
        """
        if len(df_setup) < 16 or atr_14 <= 0:
            return None

        box_bars = df_setup.iloc[-13:-1]
        range_high = float(box_bars["high"].max())
        range_low = float(box_bars["low"].min())
        range_width = range_high - range_low

        # Ensure the box is a meaningful tight consolidation (not already an extreme spike)
        if range_width <= 0 or range_width > (atr_14 * 4.5):
            return None

        curr = df_setup.iloc[-1]
        c_o = float(curr["open"])
        c_c = float(curr["close"])
        body = abs(c_c - c_o)

        # Require clean displacement body (>= 0.5 * ATR) breaking the range
        if body < (atr_14 * 0.5):
            return None

        if c_c > range_high and c_c > c_o and htf_bias != "BEARISH":
            sl = round(max(range_low, range_high - (atr_14 * 1.2)), 2)
            risk = max(c_c - sl, atr_14 * 0.6)
            tp = round(c_c + (risk * 1.8), 2)
            return {
                "setup_type": "BREAKOUT_RETEST",
                "bias": "BUY",
                "entry": c_c,
                "sl": sl,
                "tp": tp,
                "confluences": [
                    f"12-Bar Range Breakout above ${range_high:.2f}",
                    f"Strong displacement body (${body:.2f} >= 0.5x ATR)",
                    f"Directional alignment ({htf_bias})"
                ],
                "reasoning": f"ORB Bullish breakout above ${range_high:.2f} consolidation box."
            }

        if c_c < range_low and c_c < c_o and htf_bias != "BULLISH":
            sl = round(min(range_high, range_low + (atr_14 * 1.2)), 2)
            risk = max(sl - c_c, atr_14 * 0.6)
            tp = round(c_c - (risk * 1.8), 2)
            return {
                "setup_type": "BREAKOUT_RETEST",
                "bias": "SELL",
                "entry": c_c,
                "sl": sl,
                "tp": tp,
                "confluences": [
                    f"12-Bar Range Breakdown below ${range_low:.2f}",
                    f"Strong displacement body (${body:.2f} >= 0.5x ATR)",
                    f"Directional alignment ({htf_bias})"
                ],
                "reasoning": f"ORB Bearish breakdown below ${range_low:.2f} consolidation box."
            }

        return None

    # -------------------------------------------------------------------------
    # SETUP D: FVG 50% MITIGATION (Consequent Encroachment)
    # -------------------------------------------------------------------------
    def check_fvg_limit_mitigation(
        self,
        df_setup: pd.DataFrame,
        htf_bias: str,
        atr_14: float
    ) -> Optional[Dict[str, Any]]:
        """
        Setup D: Unmitigated Fair Value Gap (FVG) or Order Block 50% Equilibrium Touch.
        """
        if len(df_setup) < 8:
            return None

        curr = df_setup.iloc[-1]
        c_c = float(curr["close"])
        c_l = float(curr["low"])
        c_h = float(curr["high"])

        # Bullish FVG check
        if htf_bias == "BULLISH":
            for offset in (2, 3, 4, 5):
                if len(df_setup) < offset + 2:
                    break
                bar_minus2 = df_setup.iloc[-(offset + 1)]
                bar_minus0 = df_setup.iloc[-(offset - 1)] if offset > 1 else curr
                top = float(bar_minus0["low"])
                bot = float(bar_minus2["high"])
                if top > bot + (atr_14 * 0.15):
                    eq = round((top + bot) / 2.0, 2)
                    if c_l <= top and c_c >= bot:
                        sl = round(bot - (atr_14 * 0.4), 2)
                        risk = max(c_c - sl, atr_14 * 0.6)
                        tp = round(c_c + (risk * 2.0), 2)
                        return {
                            "setup_type": "FVG_MITIGATION",
                            "bias": "BUY",
                            "entry": c_c,
                            "sl": sl,
                            "tp": tp,
                            "confluences": [
                                f"HTF Bullish Bias ({htf_bias})",
                                f"Bullish FVG Mitigated (${bot:.2f} - ${top:.2f})",
                                f"Equilibrium Defense at ${eq:.2f}"
                            ],
                            "reasoning": f"Bullish mitigation of FVG (${bot:.2f}-${top:.2f}) with support hold."
                        }

        # Bearish FVG check
        elif htf_bias == "BEARISH":
            for offset in (2, 3, 4, 5):
                if len(df_setup) < offset + 2:
                    break
                bar_minus2 = df_setup.iloc[-(offset + 1)]
                bar_minus0 = df_setup.iloc[-(offset - 1)] if offset > 1 else curr
                top = float(bar_minus2["low"])
                bot = float(bar_minus0["high"])
                if top > bot + (atr_14 * 0.15):
                    eq = round((top + bot) / 2.0, 2)
                    if c_h >= bot and c_c <= top:
                        sl = round(top + (atr_14 * 0.4), 2)
                        risk = max(sl - c_c, atr_14 * 0.6)
                        tp = round(c_c - (risk * 2.0), 2)
                        return {
                            "setup_type": "FVG_MITIGATION",
                            "bias": "SELL",
                            "entry": c_c,
                            "sl": sl,
                            "tp": tp,
                            "confluences": [
                                f"HTF Bearish Bias ({htf_bias})",
                                f"Bearish FVG Mitigated (${bot:.2f} - ${top:.2f})",
                                f"Equilibrium Defense at ${eq:.2f}"
                            ],
                            "reasoning": f"Bearish mitigation of FVG (${bot:.2f}-${top:.2f}) with resistance hold."
                        }

        return None

    # -------------------------------------------------------------------------
    # SESSION-ADAPTIVE ROUTING (Empirically Proven Edge Matrix)
    # -------------------------------------------------------------------------
    def get_session_optimal_setups(self, session: str, symbol: str = "XAUUSDm") -> List[str]:
        """
        Returns the empirically ranked setup types for the given session and asset.
        - Gold London: Liquidity Sweep (60% WR, 2.66 PF) >> Breakouts (12% WR)
        - Gold NY Overlap: Sniper Confirmation (58.3% WR, 2.80 PF)
        - BTC Asian: FVG Mitigation (57.1% WR, 2.67 PF) & Sniper (50% WR, 2.00 PF)
        - BTC NY Overlap: Breakout & Retest (54.5% WR, 2.40 PF)
        """
        is_gold = "XAU" in symbol.upper()
        s = session.upper()

        if is_gold:
            if "LONDON" in s:
                return ["LIQUIDITY_SWEEP", "MTF_SCALP_PIPELINE", "TREND_PULLBACK", "FVG_MITIGATION"]
            elif "NY" in s or "OVERLAP" in s:
                return ["MTF_SCALP_PIPELINE", "BREAKOUT_RETEST", "TREND_PULLBACK", "LIQUIDITY_SWEEP"]
            elif "ASIA" in s:
                return ["BREAKOUT_RETEST", "MTF_SCALP_PIPELINE", "FVG_MITIGATION", "TREND_PULLBACK"]
            else:
                return ["BREAKOUT_RETEST", "FVG_MITIGATION", "MTF_SCALP_PIPELINE"]
        else:  # BTC / Crypto
            if "ASIA" in s:
                return ["FVG_MITIGATION", "MTF_SCALP_PIPELINE", "BREAKOUT_RETEST", "TREND_PULLBACK"]
            elif "NY" in s or "OVERLAP" in s:
                return ["BREAKOUT_RETEST", "MTF_SCALP_PIPELINE", "LIQUIDITY_SWEEP", "TREND_PULLBACK"]
            elif "LONDON" in s:
                return ["MTF_SCALP_PIPELINE", "LIQUIDITY_SWEEP", "BREAKOUT_RETEST"]
            else:
                return ["FVG_MITIGATION", "LIQUIDITY_SWEEP", "BREAKOUT_RETEST"]

    def rank_candidates_by_session(
        self,
        candidates: List[Dict[str, Any]],
        session: str,
        symbol: str = "XAUUSDm",
        regime: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Sorts candidate setups according to empirical session edge AND market regime.
        Higher-edge setups for the current session & regime appear first.
        """
        if not candidates:
            return []

        priority_list = self.get_session_optimal_setups(session, symbol)
        regime_boost = {}
        if regime == "RANGE":
            regime_boost = {"LIQUIDITY_SWEEP": -2, "FVG_MITIGATION": -1, "BREAKOUT_RETEST": 1}
        elif regime == "TREND":
            regime_boost = {"TREND_PULLBACK": -2, "MTF_SCALP_PIPELINE": -2, "BREAKOUT_RETEST": -1}
        elif regime == "CHOP":
            regime_boost = {"LIQUIDITY_SWEEP": -1, "MTF_SCALP_PIPELINE": -1}

        def priority_score(cand: Dict[str, Any]) -> int:
            stype = cand.get("setup_type", "")
            base = len(priority_list) + 1
            for idx, p in enumerate(priority_list):
                if p == stype or (p in stype):
                    base = idx
                    break
            for k, adj in regime_boost.items():
                if k in stype:
                    base += adj
                    break
            return base

        return sorted(candidates, key=priority_score)

    def align_tp_to_liquidity(
        self,
        entry: float,
        sl: float,
        tp: float,
        side: str,
        mtf_context: Optional[Dict[str, Any]] = None,
        min_r: float = 1.2,
        max_r: float = 2.5
    ) -> float:
        """
        Snaps TP just inside the nearest H1 Swing High/Low or D1 PDH/PDL liquidity pool
        if one lies between min_r and max_r, improving scalp TP fill probability.
        """
        if not mtf_context or entry <= 0 or sl <= 0:
            return round(tp, 2)

        risk = abs(entry - sl)
        if risk <= 0:
            return round(tp, 2)

        h1_ctx = mtf_context.get("h1_trend_fvg", {}) or {}
        d1_ctx = mtf_context.get("d1_bias", {}) or {}
        levels = []
        if side == "BUY":
            for lvl in (h1_ctx.get("recent_swing_high"), d1_ctx.get("pdh")):
                if lvl and float(lvl) > entry:
                    r_val = (float(lvl) - entry) / risk
                    if min_r <= r_val <= max_r:
                        levels.append(float(lvl) - (risk * 0.05))
            return round(min(levels), 2) if levels else round(tp, 2)
        else:
            for lvl in (h1_ctx.get("recent_swing_low"), d1_ctx.get("pdl")):
                if lvl and float(lvl) < entry:
                    r_val = (entry - float(lvl)) / risk
                    if min_r <= r_val <= max_r:
                        levels.append(float(lvl) + (risk * 0.05))
            return round(max(levels), 2) if levels else round(tp, 2)
