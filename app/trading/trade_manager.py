"""
Trade Manager — Module 5.1
HARD ARCHITECTURE RULE: Runs on every NEW CANDLE CLOSE, never on ticks.

Manages open positions deterministically:
Scalp:
- At +1R: close 50% partial.
- Once 1 new structure candle closes in favor: move SL to cost-covered breakeven
  (entry + spread + commission + buffer).
- From +1.5R: trail SL behind M1/M5 swing ± 0.3×ATR.
- Time stop: closes trade if no progress in 12 M5 candles.

Intraday:
- At +1.5R: close 40% partial.
- After M15 structure break in favor: move SL to cost-covered breakeven.
- From +2R: trail behind M15 swing ± 0.5×ATR (or Chandelier).
- Time stop: closes trade if no progress in 10 M15 candles.

Universal rules:
- NEVER move SL before +1R
- SL only moves in profit direction (never backwards)
- No SL modification while spread is abnormal
- Close / protect positions before rollover or high-impact news
- All thresholds from config.yaml!
"""

from datetime import datetime, timezone, time as dt_time
from typing import Dict, Any, List, Optional
import math
import pandas as pd

from app.config import cfg
from app.data.market_data import get_recent_swing_high, get_recent_swing_low, compute_atr, detect_recent_fvg


class TradeManager:
    def __init__(self, bridge=None, journal=None):
        self.bridge = bridge
        self.journal = journal

        # Local tracking state per ticket
        # ticket -> {
        #   "style": "scalp" | "intraday",
        #   "entry_price": float,
        #   "initial_sl": float,
        #   "initial_tp": float,
        #   "risk_dist": float,
        #   "partial_closed": bool,
        #   "breakeven_set": bool,
        #   "highest_favorable_price": float,
        #   "bars_held": int,
        #   "last_candle_timestamp": int,
        #   "last_trailed_sl": float,
        #   "open_time": datetime
        # }
        self.managed_trades: Dict[int, Dict[str, Any]] = {}

    def register_trade(
        self,
        ticket: int,
        style: str,
        entry_price: float,
        sl: float,
        tp: float,
        side: str = "BUY",
        volume: float = 0.01
    ):
        """Registers a newly executed trade into active management."""
        risk_dist = abs(entry_price - sl)
        if risk_dist < 0.20:
            risk_dist = 2.0  # sensible default risk buffer to prevent division explosion
        self.managed_trades[ticket] = {
            "ticket": ticket,
            "style": style,
            "side": side.upper(),
            "entry_price": entry_price,
            "current_sl": sl,
            "current_tp": tp,
            "initial_sl": sl,
            "initial_tp": tp,
            "volume": volume,
            "risk_dist": risk_dist,
            "partial_closed": False,
            "breakeven_set": False,
            "highest_favorable_price": entry_price,
            "bars_held": 0,
            "last_candle_timestamp": 0,
            "last_trailed_sl": sl,
            "open_time": datetime.now(timezone.utc)
        }

    def _is_virtual_sl_hit(self, ticket: int, side: str, curr_price: float) -> Optional[float]:
        """Returns the breached virtual SL price if a registered trade crossed its technical SL."""
        if not getattr(cfg.scalp_engine, "enforce_virtual_sl", True) or curr_price <= 0:
            return None
        state = self.managed_trades.get(ticket)
        if not state:
            return None
        virtual_sl = float(state.get("current_sl", 0.0) or state.get("initial_sl", 0.0) or 0.0)
        if virtual_sl <= 0:
            return None
        if side == "BUY" and curr_price <= virtual_sl:
            return virtual_sl
        if side == "SELL" and curr_price >= virtual_sl:
            return virtual_sl
        return None

    def evaluate_realtime_virtual_scalp(
        self,
        open_positions: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Evaluates virtual scalping exit conditions (fast profit harvesting & catastrophic cut)
        in real-time on every poll tick (2.0s), WITHOUT waiting for candle closes.
        """
        actions = []
        use_virtual = getattr(cfg.scalp_engine, "use_virtual_sl_tp", True)
        if not use_virtual or not open_positions:
            return actions

        min_profit_gold = getattr(cfg.scalp_engine, "min_close_profit_usd", 0.80)
        min_profit_crypto = getattr(cfg.scalp_engine, "crypto_min_close_profit_usd", 0.30)
        target_pips = getattr(cfg.scalp_engine, "target_profit_pips", 15.0)
        catastrophic_cap = getattr(cfg.scalp_engine, "catastrophic_loss_usd", 15.0)

        for pos in open_positions:
            ticket = pos.get("ticket")
            if not ticket:
                continue
            symbol = str(pos.get("symbol", "")).upper()
            is_crypto = "BTC" in symbol or "ETH" in symbol
            floating_profit = float(pos.get("profit", 0.0))
            current_sl = float(pos.get("sl", 0.0))
            comment = str(pos.get("comment", "")).upper()
            open_price = float(pos.get("open_price", 0.0))
            curr_price = float(pos.get("current_price", 0.0))
            side = str(pos.get("side", "BUY")).upper()
            vol = float(pos.get("volume", 0.01))

            # Virtual trade if sl is 0.0 or tagged with M1_FAST_SCALP / SCALP
            is_virtual = (current_sl == 0.0) or ("SCALP" in comment)
            if not is_virtual:
                continue

            contract_size = 1.0 if is_crypto else 100.0
            pip_val = contract_size * 0.10 * vol
            min_target_usd = min_profit_crypto if is_crypto else max(min_profit_gold, target_pips * pip_val)
            favorable = (curr_price - open_price) if side == "BUY" else (open_price - curr_price)

            # 1. DYNAMIC PROFIT HARVEST
            if floating_profit >= min_target_usd or (not is_crypto and floating_profit >= min_profit_gold and favorable >= (target_pips * 0.08)):
                actions.append({
                    "action": "close_position",
                    "ticket": ticket,
                    "reason": f"💰 DYNAMIC PROFIT HARVEST: Banked ${floating_profit:+.2f} ({symbol} | {vol} lots | move {favorable:+.2f})."
                })
                continue

            # 2. VIRTUAL STRATEGY SL ENFORCEMENT (Never hold losers past technical SL)
            hit_sl = self._is_virtual_sl_hit(ticket, side, curr_price)
            if hit_sl is not None:
                actions.append({
                    "action": "close_position",
                    "ticket": ticket,
                    "reason": f"🛑 VIRTUAL SL HIT: {symbol} price {curr_price:.2f} hit SL {hit_sl:.2f} (${floating_profit:+.2f})."
                })
                continue

            # 3. CATASTROPHIC STOP CUT
            if floating_profit < -abs(catastrophic_cap):
                actions.append({
                    "action": "close_position",
                    "ticket": ticket,
                    "reason": f"🚨 CATASTROPHIC STOP CUT: Drawdown -${abs(floating_profit):.2f} exceeded emergency cap (-${catastrophic_cap:.2f})."
                })
                continue

            # Patient hold during normal drawdown
        return actions

    def evaluate_candle_close(
        self,
        open_positions: List[Dict[str, Any]],
        df_candles: pd.DataFrame,
        current_spread: float,
        rolling_avg_spread: float,
        atr_14: float,
        now_utc: Optional[datetime] = None,
        of_data: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """
        Main evaluation function. Called ONLY when a new candle closes.
        Returns a list of actions to execute on MT5:
        [
            {"action": "partial_close", "ticket": ..., "volume": ...},
            {"action": "modify_sl", "ticket": ..., "new_sl": ..., "reason": ...},
            {"action": "close_position", "ticket": ..., "reason": ...}
        ]
        """
        actions = []
        now = now_utc or datetime.now(timezone.utc)
        curr_time = dt_time(now.hour, now.minute)
        weekday = now.weekday()

        if df_candles.empty or len(df_candles) < 5:
            return actions

        last_candle = df_candles.iloc[-1]
        candle_close = float(last_candle["close"])
        candle_ts = int(last_candle.get("timestamp", int(now.timestamp())))

        # Abnormal spread detection
        is_spread_abnormal = False
        if rolling_avg_spread > 0 and current_spread >= (rolling_avg_spread * cfg.spread.abnormal_multiplier):
            is_spread_abnormal = True

        for pos in open_positions:
            ticket = pos.get("ticket")
            side = str(pos.get("side", "BUY")).upper()
            open_price = float(pos.get("open_price", 0.0))
            current_sl = float(pos.get("sl", 0.0))
            current_tp = float(pos.get("tp", 0.0))
            current_vol = float(pos.get("volume", 0.01))

            if ticket not in self.managed_trades:
                # Reconcile or auto-register
                style = "scalp" if "SCALP" in str(pos.get("comment", "")).upper() else "intraday"
                self.register_trade(ticket, style, open_price, current_sl, current_tp, side=side, volume=current_vol)

            state = self.managed_trades[ticket]
            style = state["style"]
            tier_cfg = cfg.trade_manager.scalp if style == "scalp" else cfg.trade_manager.intraday
            risk_dist = state["risk_dist"]

            # Lot size & dollar risk awareness
            pos_symbol = str(pos.get("symbol", "XAUUSDm")).upper()
            contract_size = 1.0 if ("BTC" in pos_symbol or "ETH" in pos_symbol) else 100.0
            dollar_risk = round(risk_dist * contract_size * current_vol, 2)
            floating_profit = float(pos.get("profit", 0.0))

            # Track new candle bars held
            if candle_ts != state["last_candle_timestamp"]:
                state["bars_held"] += 1
                state["last_candle_timestamp"] = candle_ts

            # Track favorable expansion
            if side == "BUY":
                favorable = candle_close - open_price
                if candle_close > state["highest_favorable_price"]:
                    state["highest_favorable_price"] = candle_close
            else:
                favorable = open_price - candle_close
                if candle_close < state["highest_favorable_price"]:
                    state["highest_favorable_price"] = candle_close

            # Effective R-multiple: directly tied to lot size and floating dollar profit
            if dollar_risk >= 0.10 and abs(floating_profit) > 0.01:
                current_r = round(floating_profit / dollar_risk, 2)
            else:
                current_r = round(favorable / risk_dist, 2)

            # -------------------------------------------------------------
            # UNIVERSAL EMERGENCY CHECKS (Applies to ALL Trades: Virtual & Regular)
            # -------------------------------------------------------------
            # 1. Friday Weekend Auto-Flatten for Metals (Gold/Silver)
            if getattr(cfg.sessions, "auto_flatten_friday_metals", True):
                flatten_time = getattr(cfg.sessions, "friday_flatten_time_utc", dt_time(21, 30))
                is_metal = ("XAU" in pos_symbol or "GOLD" in pos_symbol or "XAG" in pos_symbol)
                if weekday == 4 and curr_time >= flatten_time and is_metal:
                    actions.append({
                        "action": "close_position",
                        "ticket": ticket,
                        "reason": f"FRIDAY_AUTO_FLATTEN: Closing #{ticket} [{pos_symbol}] before weekend market close."
                    })
                    continue

            # 2. Broker Rollover Protection
            if cfg.trade_manager.close_before_rollover:
                if cfg.sessions.rollover_blackout_start_utc <= curr_time <= cfg.sessions.rollover_blackout_end_utc:
                    actions.append({
                        "action": "close_position",
                        "ticket": ticket,
                        "reason": f"ROLLOVER PROTECTION: Closing #{ticket} [{pos_symbol}] before broker rollover."
                    })
                    continue

            # -------------------------------------------------------------
            # DYNAMIC VIRTUAL SCALPER: PURE PROFIT HARVESTING & PATIENT HOLD
            # Active when use_virtual_sl_tp is enabled AND trade has virtual/zero SL (or M1_FAST_SCALP)
            # -------------------------------------------------------------
            use_virtual = getattr(cfg.scalp_engine, "use_virtual_sl_tp", True)
            is_virtual_trade = use_virtual and (current_sl == 0.0 or "M1_FAST_SCALP" in str(pos.get("comment", "")).upper())
            if is_virtual_trade and style == "scalp":
                is_crypto = "BTC" in pos_symbol or "ETH" in pos_symbol
                min_profit_gold = getattr(cfg.scalp_engine, "min_close_profit_usd", 0.80)
                min_profit_crypto = getattr(cfg.scalp_engine, "crypto_min_close_profit_usd", 0.30)
                target_pips = getattr(cfg.scalp_engine, "target_profit_pips", 15.0)
                pip_value_approx = (contract_size * 0.10 * current_vol)  # e.g. for Gold: 100 * 0.10 * 0.01 = $0.10 per pip
                target_profit_usd = min_profit_crypto if is_crypto else max(min_profit_gold, target_pips * pip_value_approx)
                min_profit_close = min_profit_crypto if is_crypto else min_profit_gold
                catastrophic_cap = getattr(cfg.scalp_engine, "catastrophic_loss_usd", 15.0)

                # 1. PROFIT HARVEST TRIGGER (15-25 pips or >= min target reached)
                if floating_profit >= target_profit_usd or (not is_crypto and floating_profit >= min_profit_close and favorable >= (target_pips * 0.08)):
                    actions.append({
                        "action": "close_position",
                        "ticket": ticket,
                        "reason": f"💰 DYNAMIC PROFIT HARVEST: Banked ${floating_profit:+.2f} ({round(favorable, 2)} move / {current_vol} lots)."
                    })
                    continue

                # 2. VIRTUAL STRATEGY SL ENFORCEMENT (Protect capital at technical SL)
                hit_sl = self._is_virtual_sl_hit(ticket, side, candle_close)
                if hit_sl is not None:
                    actions.append({
                        "action": "close_position",
                        "ticket": ticket,
                        "reason": f"🛑 VIRTUAL SL HIT: {pos_symbol} close {candle_close:.2f} hit SL {hit_sl:.2f} (${floating_profit:+.2f})."
                    })
                    continue

                # 3. CATASTROPHIC STOP CUT (Emergency ceiling)
                if floating_profit < -abs(catastrophic_cap):
                    actions.append({
                        "action": "close_position",
                        "ticket": ticket,
                        "reason": f"🚨 CATASTROPHIC STOP CUT: Drawdown -${abs(floating_profit):.2f} exceeded emergency cap (-${catastrophic_cap:.2f})."
                    })
                    continue

                # Otherwise, continue holding patiently for rebound to profit!
                # In pure virtual scalping mode, do not trigger traditional BE or early time stops!
                continue

            # Update journal MAE/MFE
            if self.journal and hasattr(self.journal, "db"):
                self.journal.db.update_trade_mae_mfe(ticket, candle_close)

            # -------------------------------------------------------------
            # EMERGENCY / TIME CHECKS
            # -------------------------------------------------------------
            # Time stop: no progress in N candles
            if state["bars_held"] >= tier_cfg.time_stop_no_progress_candles and current_r < 0.5:
                actions.append({
                    "action": "close_position",
                    "ticket": ticket,
                    "reason": f"TIME STOP: Trade held {state['bars_held']} bars with no progress (Current R: {current_r:+.2f})."
                })
                continue

            # -------------------------------------------------------------
            # ORDERFLOW REVERSAL SHIELD (Protect >= +0.8R profit on whale absorption)
            # -------------------------------------------------------------
            if of_data and current_r >= 0.8 and floating_profit > 0:
                of_abs = str(of_data.get("absorption", "NONE")).upper()
                of_imb = str(of_data.get("imbalance", "NONE")).upper()
                opp_whale = (side == "BUY" and of_abs == "BEARISH_ABSORPTION" and of_imb == "SELLING_IMBALANCE") or (
                    side == "SELL" and of_abs == "BULLISH_ABSORPTION" and of_imb == "BUYING_IMBALANCE"
                )
                if opp_whale:
                    actions.append({
                        "action": "close_position",
                        "ticket": ticket,
                        "reason": f"ORDERFLOW EXIT: Banked +{current_r:.2f}R (${floating_profit:+.2f}) on opposing whale {of_abs} + {of_imb}."
                    })
                    continue

            # -------------------------------------------------------------
            # RULE 1: PARTIAL PROFIT BOOKING (Lot Size & Style Aware)
            # - For Intraday: Triggered when progress to TP reaches 80% (banks 50% partial).
            # - For Scalp: Triggered at +1.0R.
            # If lot size is 0.01 (minimum broker lot), it CANNOT be split.
            # Only positions >= 0.02 lots can scale out, leaving at least 0.01 runner.
            # -------------------------------------------------------------
            initial_tp = state.get("initial_tp", current_tp)
            tp_dist = abs(initial_tp - open_price) if initial_tp > 0 else 0.0
            progress_to_tp = (favorable / tp_dist) if tp_dist > 0.0 else 0.0

            should_trigger_partial = False
            partial_reason = ""

            if not state["partial_closed"]:
                if style == "intraday" and tp_dist > 0.0:
                    target_pct = getattr(tier_cfg, "partial_close_pct_of_tp", 0.80)
                    if progress_to_tp >= target_pct:
                        should_trigger_partial = True
                        partial_reason = f"INTRADAY MILESTONE: Reached {int(progress_to_tp*100)}% progress to TP (Target: {int(target_pct*100)}%). Banking 50% partial."
                elif current_r >= tier_cfg.partial_close_at_r:
                    should_trigger_partial = True
                    partial_reason = f"PARTIAL PROFIT: Reached +{current_r:.1f}R (${floating_profit:+.2f} on {current_vol} lots). Banking {int(tier_cfg.partial_close_pct*100)}%."

            if should_trigger_partial and current_vol >= 0.02:
                close_vol = round(current_vol * tier_cfg.partial_close_pct, 2)
                remaining_vol = round(current_vol - close_vol, 2)
                if close_vol >= 0.01 and remaining_vol >= 0.01:
                    actions.append({
                        "action": "partial_close",
                        "ticket": ticket,
                        "volume": close_vol,
                        "dollar_profit": floating_profit,
                        "current_r": current_r,
                        "reason": partial_reason
                    })
                    state["partial_closed"] = True

            # -------------------------------------------------------------
            # RULE 2: COST-COVERED BREAKEVEN SHIELD
            # - For Intraday: Triggers when price reaches 50% progress to TP.
            #   No trailing or SL movement before 50% TP distance!
            # - For Scalp: Trigger Mode "fvg" (Fair Value Gap) or "r_multiple".
            # -------------------------------------------------------------
            should_trigger_be = False
            fvg_info = None

            be_min_r = float(getattr(cfg.trade_manager, "never_move_sl_before_r", 1.0))

            if not state["breakeven_set"]:
                if style == "intraday" and tp_dist > 0.0:
                    be_pct = getattr(tier_cfg, "be_trigger_pct_of_tp", 0.50)
                    if progress_to_tp >= be_pct:
                        should_trigger_be = True
                elif current_r >= be_min_r:
                    mode = getattr(cfg.trade_manager, "be_trigger_mode", "fvg")
                    if mode == "fvg":
                        if favorable > 0:
                            min_fvg_gap = max(0.05, round(atr_14 * getattr(cfg.trade_manager, "be_fvg_min_gap_atr_ratio", 0.10), 2))
                            fvg_info = detect_recent_fvg(df_candles, side=side, entry_price=open_price, min_gap_size=min_fvg_gap, lookback_bars=6)
                            if fvg_info is not None:
                                should_trigger_be = True
                    else:
                        if current_r >= tier_cfg.be_trigger_r:
                            should_trigger_be = True

            if should_trigger_be and not state["breakeven_set"]:
                if is_spread_abnormal and cfg.trade_manager.no_sl_modify_abnormal_spread:
                    # Skip SL move while spread is spiking
                    pass
                else:
                    cushion = round(current_spread + tier_cfg.be_cushion_buffer, 2)
                    new_sl = round(open_price + cushion, 2) if side == "BUY" else round(open_price - cushion, 2)

                    # Lot-size aware profit cushion: floating profit must be positive and meaningful
                    min_profit_for_lot = max(0.20, round(0.50 * (current_vol / 0.01), 2))
                    has_lot_profit_cushion = (floating_profit >= min_profit_for_lot) if floating_profit > 0 else (current_r >= 0.5)

                    # CRITICAL SAFETY: Ensure market price is safely beyond new_sl by at least spread + 0.15
                    # This prevents setting SL on/above market price and getting instantly stopped out!
                    is_safe_distance = False
                    if side == "BUY" and candle_close > (new_sl + current_spread + 0.15) and has_lot_profit_cushion:
                        is_safe_distance = True
                    elif side == "SELL" and candle_close < (new_sl - current_spread - 0.15) and has_lot_profit_cushion:
                        is_safe_distance = True

                    can_move_be = False
                    if side == "BUY" and new_sl > current_sl and is_safe_distance:
                        can_move_be = True
                    elif side == "SELL" and (current_sl == 0.0 or new_sl < current_sl) and is_safe_distance:
                        can_move_be = True

                    if can_move_be:
                        if fvg_info is not None:
                            reason = (
                                f"BREAKEVEN SHIELD: Confirmed {fvg_info['type']} [Gap: ${fvg_info['gap_size']}]. "
                                f"Lot: {current_vol}, Profit: ${floating_profit:+.2f}. SL moved to {new_sl} (Cost-covered +${cushion:.2f})."
                            )
                        else:
                            reason = f"BREAKEVEN SHIELD: Profit reached +{current_r:.1f}R (${floating_profit:+.2f} on {current_vol} lots). SL moved to {new_sl}."

                        actions.append({
                            "action": "modify_sl",
                            "ticket": ticket,
                            "new_sl": new_sl,
                            "new_tp": current_tp,
                            "volume": current_vol,
                            "reason": reason
                        })
                        state["breakeven_set"] = True
                        state["last_trailed_sl"] = new_sl
                        continue

            # -------------------------------------------------------------
            # RULE 3: DYNAMIC TRAILING STOP
            # Controlled by cfg.trade_manager.enable_dynamic_trailing.
            # Intraday Rule: Once 80% partial profit is booked, trailing is DISABLED.
            # The risk-free runner holds patiently for 100% Take Profit!
            # -------------------------------------------------------------
            if style == "intraday" and getattr(tier_cfg, "disable_trailing_after_partial", True) and state["partial_closed"]:
                continue

            if getattr(cfg.trade_manager, "enable_dynamic_trailing", False) and current_r >= tier_cfg.trail_start_r and state["breakeven_set"]:
                if is_spread_abnormal and cfg.trade_manager.no_sl_modify_abnormal_spread:
                    continue

                trail_sl = None
                atr_buff = round(atr_14 * tier_cfg.trail_atr_buffer, 2)

                if side == "BUY":
                    # Swing low buffer
                    sw_low = get_recent_swing_low(df_candles, lookback=3)
                    candidate_sl = round((sw_low - atr_buff) if sw_low else (candle_close - (atr_14 * 1.5)), 2)
                    # Never retreat: must be higher than current SL and above open price
                    if candidate_sl > current_sl and candidate_sl > open_price and (candidate_sl - current_sl) >= 0.20:
                        trail_sl = candidate_sl

                elif side == "SELL":
                    sw_high = get_recent_swing_high(df_candles, lookback=3)
                    candidate_sl = round((sw_high + atr_buff) if sw_high else (candle_close + (atr_14 * 1.5)), 2)
                    # Must be lower than current SL and below open price
                    if (current_sl == 0.0 or candidate_sl < current_sl) and candidate_sl < open_price and (current_sl - candidate_sl) >= 0.20:
                        trail_sl = candidate_sl

                if trail_sl:
                    actions.append({
                        "action": "modify_sl",
                        "ticket": ticket,
                        "new_sl": trail_sl,
                        "new_tp": current_tp,
                        "reason": f"DYNAMIC TRAIL: Running at +{current_r:.1f}R. Trailing SL locked to {trail_sl}."
                    })
                    state["last_trailed_sl"] = trail_sl

        return actions
