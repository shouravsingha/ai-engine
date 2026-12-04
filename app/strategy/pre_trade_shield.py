"""
Pre-Trade Shield — Module 2.1
Deterministic Gatekeeper. ALL CHECKS MUST PASS BEFORE ANY TRADE IS ALLOWED.

Rules enforced:
1. Allowed sessions: London 08:00-11:30 UTC, NY overlap 13:30-16:30 UTC (configurable).
2. Spread <= 1.5x rolling 1h average and <= configurable max.
3. News blackout: 30 min before / 15 min after high-impact events.
4. No new trades during rollover (21:45-22:15 UTC) and last hour of Friday (after 20:00 UTC).
5. Daily loss cap 2% (hard stop for the day), max 6 trades/day, pause 60 min after 2 consecutive losses, stop day after 3.
6. Max 1 open position (2 only for intraday with different bias timeframe).
"""

from datetime import datetime, timezone, time as dt_time, timedelta
from typing import Dict, Any, List, Optional
import time

from app.config import cfg
from app.data.news_calendar import NewsCalendar


class PreTradeShield:
    def __init__(self, news_calendar: Optional[NewsCalendar] = None):
        self.news_calendar = news_calendar or NewsCalendar()

        # Session tracking state
        self.current_day_str: str = ""
        self.daily_start_equity: float = 0.0
        self.daily_realized_pnl: float = 0.0
        self.daily_trade_count: int = 0
        self.consecutive_losses: int = 0
        self.pause_until_timestamp: float = 0.0
        self.day_stopped: bool = False
        self.day_stop_reason: str = ""

        # Rolling spread buffer per symbol (last 60 minutes)
        self.spread_history_by_symbol: Dict[str, List[tuple]] = {}
        self.spread_history: List[tuple] = []  # Backward-compatible default alias
        self.last_close_ts_by_symbol: Dict[str, float] = {}

    def update_daily_state(self, current_equity: float, now_utc: Optional[datetime] = None):
        """Resets daily counters at 00:00 UTC and updates baseline equity."""
        now = now_utc or datetime.now(timezone.utc)
        day_str = now.strftime("%Y-%m-%d")

        if day_str != self.current_day_str:
            self.current_day_str = day_str
            self.daily_start_equity = current_equity
            self.daily_realized_pnl = 0.0
            self.daily_trade_count = 0
            self.consecutive_losses = 0
            self.pause_until_timestamp = 0.0
            self.day_stopped = False
            self.day_stop_reason = ""

        if self.daily_start_equity <= 0.0:
            self.daily_start_equity = current_equity

    def record_trade_settlement(self, pnl: float, now_ts: Optional[float] = None, symbol: Optional[str] = None):
        """Updates streak, daily count, per-symbol cooldown, and triggers cooldowns or daily halts."""
        t_now = now_ts or time.time()
        self.daily_realized_pnl += pnl
        self.daily_trade_count += 1
        if symbol:
            self.last_close_ts_by_symbol[symbol.upper()] = t_now

        if pnl < -0.01:
            self.consecutive_losses += 1
            if self.consecutive_losses >= cfg.daily_limits.consecutive_loss_threshold:
                pause_sec = cfg.daily_limits.consecutive_loss_pause_minutes * 60.0
                self.pause_until_timestamp = t_now + pause_sec
            if self.consecutive_losses >= cfg.daily_limits.stop_day_after_consecutive:
                self.day_stopped = True
                self.day_stop_reason = f"🛑 3 CONSECUTIVE LOSSES: Trading halted for the remainder of {self.current_day_str}."
        else:
            self.consecutive_losses = 0

    def add_spread_sample(self, spread_val: float, now_ts: Optional[float] = None, symbol: str = "XAUUSDm"):
        """Maintains rolling 1-hour spread history isolated per symbol."""
        t_now = now_ts or time.time()
        cutoff = t_now - (cfg.spread.rolling_avg_window_minutes * 60.0)
        sym_key = symbol.upper()
        hist = self.spread_history_by_symbol.setdefault(sym_key, [])
        hist.append((t_now, float(spread_val)))
        hist = [(t, s) for t, s in hist if t >= cutoff]
        self.spread_history_by_symbol[sym_key] = hist
        if sym_key == cfg.symbol.upper():
            self.spread_history = hist

    def get_rolling_avg_spread(self, symbol: str = "XAUUSDm") -> float:
        sym_key = symbol.upper()
        hist = self.spread_history_by_symbol.get(sym_key) or self.spread_history
        if not hist:
            return 20.0 if "BTC" in sym_key else (2.0 if "ETH" in sym_key else 0.25)
        return sum(s for _, s in hist) / len(hist)

    def is_gold_active(self, now_utc: Optional[datetime] = None) -> bool:
        """
        Returns True if Gold (XAUUSDm) is currently open and within an allowed trading window.
        Returns False when Gold is closed (weekends, off-hours, rollover, Friday close).
        """
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        weekday = now.weekday()  # 0=Mon, 4=Fri, 5=Sat, 6=Sun
        if weekday in (5, 6):
            return False

        curr_time = dt_time(now.hour, now.minute)
        # Friday after 20:00 UTC
        if weekday == 4 and curr_time >= cfg.sessions.no_trade_friday_after_utc:
            return False

        # Rollover blackout (21:45 - 22:15 UTC)
        if cfg.sessions.rollover_blackout_start_utc <= curr_time <= cfg.sessions.rollover_blackout_end_utc:
            return False

        # Check allowed session windows
        for window in cfg.sessions.allowed:
            if window.start <= curr_time < window.end:
                return True

        return False

    def is_crypto_symbol(self, symbol: str) -> bool:
        """Returns True if the symbol is a cryptocurrency (trades 24/7)."""
        s_upper = symbol.upper()
        return "BTC" in s_upper or "ETH" in s_upper

    def evaluate_shield(
        self,
        current_equity: float,
        current_spread: float,
        open_positions: List[Dict[str, Any]],
        symbol: str = "XAUUSDm",
        proposed_trade_style: str = "scalp",  # "scalp" or "intraday"
        proposed_bias_tf: str = "M15",
        now_utc: Optional[datetime] = None,
        proposed_bias: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Runs the all-must-pass pre-trade audit.
        Supports both Gold and 24/7 Crypto Fallback (BTC/ETH when Gold is closed).
        """
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        t_now = now.timestamp()
        is_crypto = self.is_crypto_symbol(symbol)
        self.update_daily_state(current_equity, now_utc=now)
        self.add_spread_sample(current_spread, now_ts=t_now, symbol=symbol)

        curr_time = dt_time(now.hour, now.minute)
        weekday = now.weekday()  # 0=Monday, 4=Friday, 5=Sat, 6=Sun

        # Weekend Check (Metals/Forex closed; Crypto is OPEN 24/7!)
        if weekday in (5, 6) and not is_crypto:
            return {
                "passed": False,
                "reasons": ["WEEKEND_CLOSED: Gold/Metals market is closed on weekends. (Crypto Fallback active)"],
                "veto_code": "WEEKEND"
            }

        # 1. Day Halt Check (Bypassed if bypass_daily_limits is True)
        if not getattr(cfg.daily_limits, "bypass_daily_limits", False):
            if self.day_stopped:
                return {
                    "passed": False,
                    "reasons": [f"DAY_STOPPED: {self.day_stop_reason}"],
                    "veto_code": "DAY_STOP"
                }

            # Daily Loss Cap Check (2% hard stop)
            if self.daily_start_equity > 0:
                daily_loss_pct = (abs(min(0.0, self.daily_realized_pnl)) / self.daily_start_equity) * 100.0
                if daily_loss_pct >= cfg.daily_limits.max_loss_pct:
                    self.day_stopped = True
                    self.day_stop_reason = f"Daily loss cap reached: -{daily_loss_pct:.2f}% >= {cfg.daily_limits.max_loss_pct}%."
                    return {
                        "passed": False,
                        "reasons": [f"DAILY_LOSS_CAP_HIT: {self.day_stop_reason}"],
                        "veto_code": "DAILY_LOSS_CAP"
                    }

            # 2. Consecutive Loss Pause Check (60-minute freeze after 2 losses)
            if t_now < self.pause_until_timestamp:
                mins_left = int((self.pause_until_timestamp - t_now) / 60) + 1
                return {
                    "passed": False,
                    "reasons": [f"STREAK_PAUSE: 2 consecutive losses. Paused for {mins_left} more minute(s)."],
                    "veto_code": "STREAK_PAUSE"
                }

            # 3. Max Trades Per Day Check
            if self.daily_trade_count >= cfg.daily_limits.max_trades_per_day:
                return {
                    "passed": False,
                    "reasons": [f"MAX_DAILY_TRADES: Daily count {self.daily_trade_count} reached cap {cfg.daily_limits.max_trades_per_day}."],
                    "veto_code": "MAX_TRADES"
                }
        elif getattr(cfg.daily_limits, "streak_cooldown_even_when_bypassed", True) and t_now < self.pause_until_timestamp:
            mins_left = int((self.pause_until_timestamp - t_now) / 60) + 1
            return {
                "passed": False,
                "reasons": [f"STREAK_PAUSE: Consecutive losses cooldown active ({mins_left}m remaining)."],
                "veto_code": "STREAK_PAUSE"
            }

        # Per-symbol post-trade cooldown to prevent rapid-fire overtrading
        sym_cooldown_mins = getattr(cfg.daily_limits, "symbol_cooldown_minutes", 0)
        if sym_cooldown_mins > 0:
            last_sym_close = self.last_close_ts_by_symbol.get(symbol.upper(), 0.0)
            if last_sym_close > 0 and (t_now - last_sym_close) < (sym_cooldown_mins * 60.0):
                rem_mins = int(((last_sym_close + sym_cooldown_mins * 60.0) - t_now) / 60) + 1
                return {
                    "passed": False,
                    "reasons": [f"SYMBOL_COOLDOWN: {symbol} cooling down ({rem_mins}m left after last trade)."],
                    "veto_code": "SYMBOL_COOLDOWN"
                }

        # 4. Open Positions Cap (respects config.yaml max_open_positions & allows multiple positions if limit allows)
        active_pos_count = len(open_positions)
        max_pos = cfg.daily_limits.max_open_positions
        if active_pos_count >= max_pos:
            return {
                "passed": False,
                "reasons": [f"POSITION_LIMIT: Already holding max {active_pos_count}/{max_pos} position(s)."],
                "veto_code": "MAX_POSITIONS"
            }

        # Dedicated Per-Symbol Limits & Same-Symbol Opposite Hedge Protection
        sym_upper = symbol.upper()
        matching_sym_pos = [p for p in open_positions if str(p.get("symbol", "")).upper() == sym_upper]
        if getattr(cfg.daily_limits, "block_same_symbol_opposite_side", True) and proposed_bias in ("BUY", "SELL"):
            for p in matching_sym_pos:
                p_side = str(p.get("side", "")).upper() or ("BUY" if p.get("type") == 0 else ("SELL" if p.get("type") == 1 else ""))
                if p_side in ("BUY", "SELL") and p_side != proposed_bias:
                    return {
                        "passed": False,
                        "reasons": [f"SAME_SYMBOL_HEDGE: {symbol} already holds {p_side}; blocking opposite {proposed_bias}."],
                        "veto_code": "SAME_SYMBOL_HEDGE"
                    }
        if is_crypto:
            max_crypto_sym = getattr(cfg.daily_limits, "max_open_crypto_positions", 2)
            if len(matching_sym_pos) >= max_crypto_sym:
                return {
                    "passed": False,
                    "reasons": [f"POSITION_LIMIT: Crypto {symbol} already at limit ({len(matching_sym_pos)}/{max_crypto_sym})."],
                    "veto_code": "MAX_SYMBOL_POSITIONS"
                }
        else:
            max_gold_sym = getattr(cfg.daily_limits, "max_open_gold_positions", 4)
            if len(matching_sym_pos) >= max_gold_sym:
                return {
                    "passed": False,
                    "reasons": [f"POSITION_LIMIT: Gold ({symbol}) already at limit ({len(matching_sym_pos)}/{max_gold_sym})."],
                    "veto_code": "MAX_SYMBOL_POSITIONS"
                }

        # Portfolio Directional Correlation Shield
        corr_enabled = getattr(cfg.daily_limits, "correlation_shield_enabled", True)
        max_same_dir = getattr(cfg.daily_limits, "max_same_direction_portfolio", 2)
        if corr_enabled and open_positions and proposed_bias in ("BUY", "SELL"):
            same_dir_count = 0
            for p in open_positions:
                p_type = p.get("type")
                p_side = p.get("side")
                is_same = False
                if p_side:
                    is_same = (str(p_side).upper() == proposed_bias)
                elif p_type is not None:
                    # In MT5: 0=BUY, 1=SELL
                    is_same = (p_type == 0 and proposed_bias == "BUY") or (p_type == 1 and proposed_bias == "SELL")
                if is_same:
                    same_dir_count += 1

            if same_dir_count >= max_same_dir:
                return {
                    "passed": False,
                    "reasons": [f"CORRELATION_VETO: Already holding {same_dir_count} {proposed_bias} positions across portfolio. Max allowed in same direction is {max_same_dir}."],
                    "veto_code": "CORRELATION_LIMIT"
                }

        if max_pos == 1 and active_pos_count >= 1:
            if proposed_trade_style != "intraday":
                return {
                    "passed": False,
                    "reasons": ["POSITION_LIMIT: Max 1 position for scalp trades."],
                    "veto_code": "MAX_POSITIONS"
                }
            for pos in open_positions:
                pos_tf = pos.get("timeframe", "M15")
                if pos_tf == proposed_bias_tf:
                    return {
                        "passed": False,
                        "reasons": [f"POSITION_LIMIT: Open position on {pos_tf} exists. Intraday second position requires different timeframe."],
                        "veto_code": "SAME_TF_POSITION"
                    }

        # 5. Friday Last Hour Check (No new trades after 20:00 UTC on Friday for Gold)
        if weekday == 4 and curr_time >= cfg.sessions.no_trade_friday_after_utc and not is_crypto:
            return {
                "passed": False,
                "reasons": [f"FRIDAY_CLOSE_BUFFER: No new entries after {cfg.sessions.no_trade_friday_after_utc.strftime('%H:%M')} UTC on Friday."],
                "veto_code": "FRIDAY_CLOSE"
            }

        # 6. Broker Rollover Window Check (21:45 - 22:15 UTC for Gold)
        if cfg.sessions.rollover_blackout_start_utc <= curr_time <= cfg.sessions.rollover_blackout_end_utc and not is_crypto:
            return {
                "passed": False,
                "reasons": [f"ROLLOVER_BLACKOUT: Rollover window active ({cfg.sessions.rollover_blackout_start_utc.strftime('%H:%M')} - {cfg.sessions.rollover_blackout_end_utc.strftime('%H:%M')} UTC)."],
                "veto_code": "ROLLOVER"
            }

        # 7. Allowed Sessions Window Check
        # For Gold: London (08:00 - 11:30 UTC), NY Overlap (13:30 - 16:30 UTC)
        # For Crypto Fallback: 24/7 continuous trading when Gold is off!
        in_allowed_session = False
        active_session_name = ""

        if is_crypto and cfg.crypto_fallback.trade_24_7:
            in_allowed_session = True
            active_session_name = "CRYPTO_24_7"
        else:
            for window in cfg.sessions.allowed:
                if window.start <= curr_time < window.end:
                    in_allowed_session = True
                    active_session_name = window.name
                    break

        if not in_allowed_session:
            return {
                "passed": False,
                "reasons": [f"SESSION_FILTER: Current UTC time ({curr_time.strftime('%H:%M')}) is outside allowed windows (London 08:00-11:30, NY Overlap 13:30-16:30)."],
                "veto_code": "OUTSIDE_SESSION"
            }

        # 8. Spread Filter Check
        max_allowed_spread = cfg.crypto_fallback.max_spread.get(symbol, 35.0) if is_crypto else cfg.spread.max_absolute
        if current_spread > max_allowed_spread:
            return {
                "passed": False,
                "reasons": [f"SPREAD_TOO_HIGH: Current spread {current_spread:.2f} > ceiling {max_allowed_spread:.2f} for {symbol}."],
                "veto_code": "SPREAD_ABSOLUTE"
            }

        rolling_avg = self.get_rolling_avg_spread(symbol=symbol)
        max_relative_spread = rolling_avg * cfg.spread.max_relative_to_avg
        if not is_crypto and current_spread > max_relative_spread and current_spread > 0.30:
            return {
                "passed": False,
                "reasons": [f"SPREAD_EXPANSION: Current spread {current_spread:.2f} > 1.5x rolling avg ({rolling_avg:.2f} × {cfg.spread.max_relative_to_avg} = {max_relative_spread:.2f})."],
                "veto_code": "SPREAD_RELATIVE"
            }

        # 9. High-Impact News Blackout Check (30m before / 15m after)
        news_check = self.news_calendar.is_in_blackout(now_utc=now)
        if news_check.get("blackout"):
            return {
                "passed": False,
                "reasons": [f"NEWS_BLACKOUT: {news_check.get('reason')}"],
                "veto_code": "NEWS_BLACKOUT"
            }

        # All gates passed!
        return {
            "passed": True,
            "reasons": [],
            "veto_code": None,
            "session": active_session_name,
            "rolling_avg_spread": round(rolling_avg, 3),
            "current_spread": round(current_spread, 3),
            "daily_trade_count": self.daily_trade_count,
            "daily_realized_pnl": round(self.daily_realized_pnl, 2)
        }
