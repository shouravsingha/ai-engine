"""
Deterministic Rules & Risk Engine — Module 3.2
HARD ARCHITECTURE RULE: Gemini proposes; deterministic code decides.

Validates every proposal from Gemini or Strategy Layer:
1. HTF Bias alignment: Proposal must trade in HTF direction.
2. Confluence count: >= 3 confluences required.
3. SL beyond structure swing + (0.5 to 1.0) * ATR(14) buffer.
4. Round number check: Never allow SL at round numbers ($x.00, $x.50).
5. SL distance reasonableness:
   - Must be > 3x spread (avoid immediate spread noise)
   - Must be <= 2.5x ATR (avoid excessively wide stops)
6. Min RR ratio:
   - Scalp >= 1:1.5
   - Intraday >= 1:2.0
"""

import math
from typing import Dict, Any, List, Optional, Tuple

from app.config import cfg


class RulesEngine:
    def __init__(self):
        self.min_confluences = cfg.strategy.min_confluences
        self.trade_htf_only = cfg.strategy.trade_htf_direction_only
        self.avoid_round_buffer = cfg.sl_tp.avoid_round_number_buffer
        self.min_sl_vs_spread = cfg.sl_tp.min_sl_vs_spread_mult
        self.max_sl_distance_atr = cfg.sl_tp.max_sl_distance_atr_mult
        self.min_rr_scalp = cfg.sl_tp.min_rr_scalp
        self.min_rr_intraday = cfg.sl_tp.min_rr_intraday

    def is_round_number(self, price: float, symbol: str = "XAUUSDm", buffer: Optional[float] = None) -> bool:
        """
        Checks if price is within `buffer` of a psychological round number.
        Institutional stop hunts target exact round figures.
        """
        s_upper = symbol.upper()
        if "BTC" in s_upper:
            # Multiples of 100 (e.g. 85000, 85100)
            buf = buffer if buffer is not None else 5.0
            remainder = abs(price - round(price / 100.0) * 100.0)
            return remainder <= buf
        elif "ETH" in s_upper:
            # Multiples of 10 (e.g. 2800, 2810)
            buf = buffer if buffer is not None else 1.0
            remainder = abs(price - round(price / 10.0) * 10.0)
            return remainder <= buf
        else:
            # Gold: Multiples of 0.50 (e.g. 2700.00, 2700.50)
            buf = buffer if buffer is not None else self.avoid_round_buffer
            remainder = abs(price - (round(price * 2.0) / 2.0))
            return remainder <= buf

    def adjust_sl_away_from_round_number(self, sl: float, side: str, symbol: str = "XAUUSDm") -> float:
        """
        Nudges SL away from round numbers:
        For BUY: nudges slightly lower.
        For SELL: nudges slightly higher.
        """
        s_upper = symbol.upper()
        if "BTC" in s_upper:
            nudge = 8.0
        elif "ETH" in s_upper:
            nudge = 1.5
        else:
            nudge = self.avoid_round_buffer + 0.05

        if self.is_round_number(sl, symbol=symbol):
            if side == "BUY":
                return round(sl - nudge, 2)
            else:
                return round(sl + nudge, 2)
        return round(sl, 2)

    def validate_proposal(
        self,
        proposal: Dict[str, Any],
        style: str,  # "scalp" or "intraday"
        htf_bias: str,  # "BULLISH", "BEARISH", "NEUTRAL"
        current_price: float,
        current_spread: float,
        atr_14: float,
        symbol: str = "XAUUSDm",
        swing_high: Optional[float] = None,
        swing_low: Optional[float] = None,
        open_positions: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Strict deterministic validation. Can VETO any proposal.
        """
        bias = proposal.get("bias", "NEUTRAL").upper()
        entry = float(proposal.get("entry", 0.0))
        raw_sl = float(proposal.get("sl", 0.0))
        raw_tp = float(proposal.get("tp", 0.0))
        confluences = proposal.get("confluences", [])
        setup_type = proposal.get("setup_type", "NONE")

        # 0. Basic Sanity Check
        if bias not in ("BUY", "SELL"):
            return {"approved": False, "reason": "Proposal bias is not BUY or SELL."}
        if entry <= 0.0 or raw_sl <= 0.0 or raw_tp <= 0.0:
            return {"approved": False, "reason": "Invalid entry, SL, or TP prices."}

        # 1. Directional SL/TP Logic
        if bias == "BUY" and (raw_sl >= entry or raw_tp <= entry):
            return {"approved": False, "reason": "BUY order must have SL < entry and TP > entry."}
        if bias == "SELL" and (raw_sl <= entry or raw_tp >= entry):
            return {"approved": False, "reason": "SELL order must have SL > entry and TP < entry."}

        # 2. HTF Bias Alignment
        if self.trade_htf_only:
            expected_bias = "BUY" if htf_bias == "BULLISH" else ("SELL" if htf_bias == "BEARISH" else "NEUTRAL")
            if expected_bias != "NEUTRAL" and bias != expected_bias:
                return {
                    "approved": False,
                    "reason": f"HTF VETO: Proposed {bias} conflicts with HTF bias {htf_bias}."
                }

        # 3. Minimum Confluences Check (>= 3)
        if len(confluences) < self.min_confluences:
            return {
                "approved": False,
                "reason": f"CONFLUENCE VETO: {len(confluences)} confluences provided; minimum {self.min_confluences} required."
            }

        # 3a. Same-Symbol Opposite-Direction Hedge VETO
        if getattr(cfg.daily_limits, "block_same_symbol_opposite_side", True) and open_positions and bias in ("BUY", "SELL"):
            sym_upper = symbol.upper()
            for p in open_positions:
                if str(p.get("symbol", "")).upper() != sym_upper:
                    continue
                p_side = str(p.get("side", "")).upper() or ("BUY" if p.get("type") == 0 else ("SELL" if p.get("type") == 1 else ""))
                if p_side in ("BUY", "SELL") and p_side != bias:
                    return {
                        "approved": False,
                        "reason": f"SAME_SYMBOL_HEDGE VETO: {symbol} already has an open {p_side} position; blocking opposite {bias}."
                    }

        # 3b. Portfolio Correlation Exposure VETO
        corr_enabled = getattr(cfg.daily_limits, "correlation_shield_enabled", True)
        max_same_dir = getattr(cfg.daily_limits, "max_same_direction_portfolio", 2)
        if corr_enabled and open_positions and bias in ("BUY", "SELL"):
            same_dir_count = 0
            for p in open_positions:
                p_side = p.get("side")
                p_type = p.get("type")
                is_same = False
                if p_side:
                    is_same = (str(p_side).upper() == bias)
                elif p_type is not None:
                    is_same = (p_type == 0 and bias == "BUY") or (p_type == 1 and bias == "SELL")
                if is_same:
                    same_dir_count += 1
            if same_dir_count >= max_same_dir:
                return {
                    "approved": False,
                    "reason": f"CORRELATION VETO: Portfolio already holds {same_dir_count} {bias} positions. Cap is {max_same_dir}."
                }

        # 3c. OrderFlow Contradiction VETO
        of_alignment = str(proposal.get("orderflow_alignment", "")).upper()
        if of_alignment == "CONTRA":
            return {
                "approved": False,
                "reason": f"ORDERFLOW VETO: {proposal.get('orderflow_reason', 'Order Flow contradicts trade direction.')}"
            }
        # Also detect any raw opposing OrderFlow confluence tags on the proposal
        for cnf in confluences:
            cnf_l = str(cnf).lower()
            if bias == "BUY" and ("sell imbalance" in cnf_l or "bearish absorption" in cnf_l or "falling cvd" in cnf_l):
                return {
                    "approved": False,
                    "reason": f"ORDERFLOW VETO: BUY conflicts with '{cnf}'."
                }
            if bias == "SELL" and ("buy imbalance" in cnf_l or "bullish absorption" in cnf_l or "rising cvd" in cnf_l):
                return {
                    "approved": False,
                    "reason": f"ORDERFLOW VETO: SELL conflicts with '{cnf}'."
                }

        # 4. Round Number Protection
        adjusted_sl = self.adjust_sl_away_from_round_number(raw_sl, bias, symbol=symbol)

        # 5. Risk-to-Reward Ratio Check & Auto-Fit
        risk_dist = abs(entry - adjusted_sl)
        reward_dist = abs(raw_tp - entry)
        if risk_dist <= 0:
            return {"approved": False, "reason": "Risk distance is zero."}

        rrr = round(reward_dist / risk_dist, 2)
        min_required_rr = self.min_rr_scalp if style == "scalp" else self.min_rr_intraday
        if rrr < min_required_rr:
            # Auto-stretch TP to ensure minimum required R:R or quick-scalp target
            if bias == "BUY":
                raw_tp = round(entry + (risk_dist * min_required_rr), 2)
            else:
                raw_tp = round(entry - (risk_dist * min_required_rr), 2)
            reward_dist = abs(raw_tp - entry)
            rrr = min_required_rr

        # 6. SL Distance vs Spread Check
        # Avoid choke stops where broker spread eats the trade instantly
        if risk_dist < (current_spread * self.min_sl_vs_spread):
            return {
                "approved": False,
                "reason": f"SL CHOKE VETO: SL distance ${risk_dist:.2f} is too tight for current spread ${current_spread:.2f} (needs > {self.min_sl_vs_spread}x spread)."
            }

        # 7. SL Distance vs ATR Check
        # Accommodates deep structural swings while avoiding extreme runaway spikes
        if atr_14 > 0 and risk_dist > (atr_14 * self.max_sl_distance_atr):
            return {
                "approved": False,
                "reason": f"SL EXCESSIVE VETO: SL distance ${risk_dist:.2f} exceeds {self.max_sl_distance_atr}x ATR (${atr_14:.2f})."
            }

        # 8. Structure Placement Verification & Bounded Auto-Stretch
        # Zone-anchored setups (M1_FAST_SCALP, FVG_MITIGATION, BREAKOUT_RETEST) already anchor SL
        # to exact candle/FVG/retest structure; never stretch them to a distant 60-bar M5 swing extreme!
        zone_anchored = setup_type in ("M1_FAST_SCALP", "FVG_MITIGATION", "BREAKOUT_RETEST")
        if not zone_anchored:
            max_allowed_sl_dist = (atr_14 * self.max_sl_distance_atr) if atr_14 > 0 else float("inf")
            if swing_low and bias == "BUY" and adjusted_sl > swing_low:
                cand_sl = round(swing_low - (atr_14 * cfg.sl_tp.sl_structure_buffer_atr_min), 2)
                cand_sl = self.adjust_sl_away_from_round_number(cand_sl, bias, symbol=symbol)
                cand_dist = abs(entry - cand_sl)
                if cand_dist <= max_allowed_sl_dist:
                    adjusted_sl = cand_sl
                    risk_dist = cand_dist
                    rrr = round(reward_dist / risk_dist, 2)
                    if rrr < min_required_rr:
                        raw_tp = round(entry + (risk_dist * min_required_rr), 2)
                        reward_dist = abs(raw_tp - entry)
                        rrr = min_required_rr

            if swing_high and bias == "SELL" and adjusted_sl < swing_high:
                cand_sl = round(swing_high + (atr_14 * cfg.sl_tp.sl_structure_buffer_atr_min), 2)
                cand_sl = self.adjust_sl_away_from_round_number(cand_sl, bias, symbol=symbol)
                cand_dist = abs(cand_sl - entry)
                if cand_dist <= max_allowed_sl_dist:
                    adjusted_sl = cand_sl
                    risk_dist = cand_dist
                    rrr = round(reward_dist / risk_dist, 2)
                    if rrr < min_required_rr:
                        raw_tp = round(entry - (risk_dist * min_required_rr), 2)
                        reward_dist = abs(entry - raw_tp)
                        rrr = min_required_rr

        return {
            "approved": True,
            "bias": bias,
            "setup_type": setup_type,
            "entry": round(entry, 2),
            "sl": round(adjusted_sl, 2),
            "tp": round(raw_tp, 2),
            "risk_dist": round(risk_dist, 2),
            "reward_dist": round(reward_dist, 2),
            "rrr": rrr,
            "confluences": confluences,
            "reason": "All deterministic risk & structure rules passed with auto-fit TP."
        }
