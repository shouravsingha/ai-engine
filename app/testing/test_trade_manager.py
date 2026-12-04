"""
Unit tests for Trade Manager
Validates:
- Never moving SL before +1R
- Partial close trigger at +1R
- Cost-covered Breakeven shield
- Trailing SL strictly in profit direction (never backwards)
- Time stop on stagnant trades
- FVG-based Breakeven confirmation
- Lot-size aware profit booking and breakeven
"""

import unittest
from datetime import datetime, timezone
import pandas as pd

from app.trading.trade_manager import TradeManager
from app.config import cfg


class TestTradeManager(unittest.TestCase):
    def setUp(self):
        self.tm = TradeManager()
        # Fixed 10:00 UTC time to prevent rollover blackout triggers during late UTC test runs
        self.fixed_now = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)

    def _make_candles(self, last_close=2700.0, timestamp=1000, n=8):
        rows = []
        for i in range(n):
            ts = timestamp - (n - 1 - i) * 60
            close_val = last_close if i == n - 1 else 2700.0
            rows.append({
                "timestamp": ts,
                "open": close_val - 0.5,
                "high": close_val + 1.0,
                "low": close_val - 1.0,
                "close": close_val,
                "tick_volume": 100
            })
        return pd.DataFrame(rows)

    def test_never_move_sl_before_plus_1r(self):
        # BUY at 2700.0, SL 2697.0 (risk_dist = 3.0). At +0.5R (price 2701.5), NO SL move should occur.
        self.tm.register_trade(ticket=101, style="scalp", entry_price=2700.0, sl=2697.0, tp=2706.0, side="BUY")
        df = self._make_candles(last_close=2701.5, timestamp=1000)

        actions = self.tm.evaluate_candle_close(
            open_positions=[{"ticket": 101, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2706.0, "volume": 0.02}],
            df_candles=df,
            current_spread=0.25,
            rolling_avg_spread=0.25,
            atr_14=2.0,
            now_utc=self.fixed_now
        )
        sl_actions = [a for a in actions if a["action"] == "modify_sl"]
        self.assertEqual(len(sl_actions), 0)

    def test_partial_and_be_at_plus_1r(self):
        # BUY at 2700.0, SL 2697.0 (risk = 3.0). Price reaches 2703.1 (+1.03R)
        prev_mode = cfg.trade_manager.be_trigger_mode
        cfg.trade_manager.be_trigger_mode = "r_multiple"
        try:
            self.tm.register_trade(ticket=102, style="scalp", entry_price=2700.0, sl=2697.0, tp=2706.0, side="BUY", volume=0.02)
            df = self._make_candles(last_close=2703.1, timestamp=2000)

            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 102, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2706.0, "volume": 0.02}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=2.0,
                now_utc=self.fixed_now
            )
            types = [a["action"] for a in actions]
            self.assertIn("partial_close", types)
            self.assertIn("modify_sl", types)

            be_action = next(a for a in actions if a["action"] == "modify_sl")
            self.assertGreater(be_action["new_sl"], 2700.0)
        finally:
            cfg.trade_manager.be_trigger_mode = prev_mode

    def test_fvg_breakeven_trigger(self):
        # BUY at 2700.0. Market creates a confirmed Bullish FVG above entry.
        prev_mode = cfg.trade_manager.be_trigger_mode
        cfg.trade_manager.be_trigger_mode = "fvg"
        try:
            self.tm.register_trade(ticket=105, style="scalp", entry_price=2700.0, sl=2697.0, tp=2708.0, side="BUY", volume=0.02)
            rows = [
                {"timestamp": 100, "open": 2699.0, "high": 2700.5, "low": 2698.5, "close": 2700.0, "tick_volume": 100},
                {"timestamp": 200, "open": 2700.0, "high": 2700.8, "low": 2699.2, "close": 2700.2, "tick_volume": 100},
                {"timestamp": 300, "open": 2700.2, "high": 2701.0, "low": 2699.8, "close": 2700.8, "tick_volume": 100},
                {"timestamp": 400, "open": 2700.8, "high": 2704.0, "low": 2700.8, "close": 2703.8, "tick_volume": 200},
                {"timestamp": 500, "open": 2703.8, "high": 2704.5, "low": 2702.5, "close": 2703.5, "tick_volume": 150},
            ]
            df = pd.DataFrame(rows)

            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 105, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2708.0, "volume": 0.02, "profit": 7.0}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=2.0,
                now_utc=self.fixed_now
            )

            modify_actions = [a for a in actions if a["action"] == "modify_sl"]
            self.assertEqual(len(modify_actions), 1)
            self.assertIn("BULLISH_FVG", modify_actions[0]["reason"])
            self.assertGreater(modify_actions[0]["new_sl"], 2700.0)
            self.assertTrue(self.tm.managed_trades[105]["breakeven_set"])
        finally:
            cfg.trade_manager.be_trigger_mode = prev_mode

    def test_fvg_breakeven_does_not_trigger_without_fvg(self):
        # BUY at 2700.0. Price is positive (2701.5), but no FVG formed (wicks overlap).
        prev_mode = cfg.trade_manager.be_trigger_mode
        cfg.trade_manager.be_trigger_mode = "fvg"
        try:
            self.tm.register_trade(ticket=106, style="scalp", entry_price=2700.0, sl=2697.0, tp=2708.0, side="BUY", volume=0.02)
            rows = [
                {"timestamp": 100, "open": 2699.0, "high": 2700.5, "low": 2698.5, "close": 2700.0, "tick_volume": 100},
                {"timestamp": 200, "open": 2700.0, "high": 2701.2, "low": 2699.2, "close": 2700.8, "tick_volume": 100},
                {"timestamp": 300, "open": 2700.8, "high": 2702.0, "low": 2700.2, "close": 2701.8, "tick_volume": 100},
                {"timestamp": 400, "open": 2701.8, "high": 2702.2, "low": 2700.5, "close": 2701.5, "tick_volume": 100},
            ]
            df = pd.DataFrame(rows)

            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 106, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2708.0, "volume": 0.02}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=2.0,
                now_utc=self.fixed_now
            )

            modify_actions = [a for a in actions if a["action"] == "modify_sl"]
            self.assertEqual(len(modify_actions), 0, "Should NOT move SL to BE without an FVG!")
            self.assertFalse(self.tm.managed_trades[106]["breakeven_set"])
        finally:
            cfg.trade_manager.be_trigger_mode = prev_mode

    def test_dynamic_trailing_disabled_by_default(self):
        prev_trail = cfg.trade_manager.enable_dynamic_trailing
        cfg.trade_manager.enable_dynamic_trailing = False
        try:
            self.tm.register_trade(ticket=107, style="scalp", entry_price=2700.0, sl=2700.35, tp=2708.0, side="BUY")
            self.tm.managed_trades[107]["breakeven_set"] = True

            df = self._make_candles(last_close=2706.0, timestamp=3000)
            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 107, "side": "BUY", "open_price": 2700.0, "sl": 2700.35, "tp": 2708.0, "volume": 0.01}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=1.5,
                now_utc=self.fixed_now
            )
            modify_actions = [a for a in actions if a["action"] == "modify_sl"]
            self.assertEqual(len(modify_actions), 0, "No trailing after BE should occur when dynamic trailing is disabled!")
        finally:
            cfg.trade_manager.enable_dynamic_trailing = prev_trail

    def test_trail_strictly_in_profit_direction_when_enabled(self):
        prev_trail = cfg.trade_manager.enable_dynamic_trailing
        cfg.trade_manager.enable_dynamic_trailing = True
        try:
            self.tm.register_trade(ticket=103, style="scalp", entry_price=2700.0, sl=2700.35, tp=2708.0, side="BUY")
            self.tm.managed_trades[103]["breakeven_set"] = True

            df = self._make_candles(last_close=2705.5, timestamp=3000)
            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 103, "side": "BUY", "open_price": 2700.0, "sl": 2700.35, "tp": 2708.0, "volume": 0.01}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=1.5,
                now_utc=self.fixed_now
            )
            for a in actions:
                if a["action"] == "modify_sl":
                    self.assertGreater(a["new_sl"], 2700.35)
        finally:
            cfg.trade_manager.enable_dynamic_trailing = prev_trail

    def test_time_stop_triggers_after_max_bars_no_progress(self):
        self.tm.register_trade(ticket=104, style="scalp", entry_price=2700.0, sl=2697.0, tp=2706.0, side="BUY")
        for i in range(13):
            df = self._make_candles(last_close=2700.1, timestamp=10000 + (i * 300))
            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 104, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2706.0, "volume": 0.01}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=2.0,
                now_utc=self.fixed_now
            )

        close_actions = [a for a in actions if a["action"] == "close_position"]
        self.assertGreater(len(close_actions), 0)
        self.assertIn("TIME STOP", close_actions[0]["reason"])

    def test_lot_size_001_cannot_partial_close(self):
        prev_mode = cfg.trade_manager.be_trigger_mode
        cfg.trade_manager.be_trigger_mode = "r_multiple"
        try:
            self.tm.register_trade(ticket=108, style="scalp", entry_price=2700.0, sl=2697.0, tp=2706.0, side="BUY", volume=0.01)
            df = self._make_candles(last_close=2703.5, timestamp=2000)

            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 108, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2706.0, "volume": 0.01, "profit": 3.50}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=2.0,
                now_utc=self.fixed_now
            )
            partial_actions = [a for a in actions if a["action"] == "partial_close"]
            self.assertEqual(len(partial_actions), 0, "0.01 lot position should NOT be partially closed!")
        finally:
            cfg.trade_manager.be_trigger_mode = prev_mode

    def test_lot_size_002_can_partial_close(self):
        prev_mode = cfg.trade_manager.be_trigger_mode
        cfg.trade_manager.be_trigger_mode = "r_multiple"
        try:
            self.tm.register_trade(ticket=109, style="scalp", entry_price=2700.0, sl=2697.0, tp=2706.0, side="BUY", volume=0.02)
            df = self._make_candles(last_close=2703.5, timestamp=2000)

            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 109, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2706.0, "volume": 0.02, "profit": 7.00}],
                df_candles=df,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=2.0,
                now_utc=self.fixed_now
            )
            partial_actions = [a for a in actions if a["action"] == "partial_close"]
            self.assertEqual(len(partial_actions), 1)
            self.assertEqual(partial_actions[0]["volume"], 0.01)
        finally:
            cfg.trade_manager.be_trigger_mode = prev_mode

    def test_fvg_breakeven_blocked_below_min_r(self):
        """Even in FVG mode, SL must NOT move to BE before never_move_sl_before_r (+1.0R)."""
        prev_mode = cfg.trade_manager.be_trigger_mode
        cfg.trade_manager.be_trigger_mode = "fvg"
        try:
            self.tm.register_trade(ticket=110, style="scalp", entry_price=2700.0, sl=2695.0, tp=2710.0, side="BUY", volume=0.01)
            rows = [
                {"timestamp": 100, "open": 2699.0, "high": 2700.5, "low": 2698.5, "close": 2700.0, "tick_volume": 100},
                {"timestamp": 200, "open": 2700.0, "high": 2700.5, "low": 2699.2, "close": 2700.1, "tick_volume": 100},
                {"timestamp": 300, "open": 2700.1, "high": 2701.5, "low": 2700.9, "close": 2701.2, "tick_volume": 200},
                {"timestamp": 400, "open": 2701.2, "high": 2701.6, "low": 2701.0, "close": 2701.1, "tick_volume": 150},
            ]
            df = pd.DataFrame(rows)
            actions = self.tm.evaluate_candle_close(
                open_positions=[{"ticket": 110, "side": "BUY", "open_price": 2700.0, "sl": 2695.0, "tp": 2710.0, "volume": 0.01, "profit": 1.10}],
                df_candles=df,
                current_spread=0.20,
                rolling_avg_spread=0.20,
                atr_14=2.0,
                now_utc=self.fixed_now
            )
            modify_actions = [a for a in actions if a["action"] == "modify_sl"]
            self.assertEqual(len(modify_actions), 0, "Should NOT move SL to BE at +0.22R even if M5 FVG formed.")
        finally:
            cfg.trade_manager.be_trigger_mode = prev_mode

    def test_orderflow_reversal_shield_exits_at_profit(self):
        """When >= +0.8R and strong opposing whale absorption + imbalance occurs, bank profit."""
        self.tm.register_trade(ticket=111, style="scalp", entry_price=2700.0, sl=2697.0, tp=2706.0, side="BUY", volume=0.01)
        df = self._make_candles(last_close=2702.6, timestamp=4000)
        actions = self.tm.evaluate_candle_close(
            open_positions=[{"ticket": 111, "side": "BUY", "open_price": 2700.0, "sl": 2697.0, "tp": 2706.0, "volume": 0.01, "profit": 2.60}],
            df_candles=df,
            current_spread=0.20,
            rolling_avg_spread=0.20,
            atr_14=2.0,
            now_utc=self.fixed_now,
            of_data={"absorption": "BEARISH_ABSORPTION", "imbalance": "SELLING_IMBALANCE"}
        )
        close_actions = [a for a in actions if a["action"] == "close_position"]
        self.assertEqual(len(close_actions), 1)
        self.assertIn("ORDERFLOW EXIT", close_actions[0]["reason"])


if __name__ == "__main__":
    unittest.main()
