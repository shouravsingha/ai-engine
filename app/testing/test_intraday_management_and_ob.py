import unittest
from datetime import datetime, timezone
import pandas as pd
from unittest.mock import MagicMock

from app.config import cfg
from app.trading.trade_manager import TradeManager
from app.trading.position_sizer import PositionSizer
from app.strategy.strategy_layer import StrategyLayer


class TestIntradayManagementAndOB(unittest.TestCase):

    def setUp(self):
        self.tm = TradeManager()
        self.sizer = PositionSizer()
        self.strategy = StrategyLayer()

    def test_intraday_position_sizer_provides_splittable_lot(self):
        """Tests that intraday trades size to at least 0.02 lots so 50% partial is executable on MT5."""
        res = self.sizer.calculate_lots(
            account_equity=150.0,
            entry=2700.0,
            sl=2698.0,  # $2.00 risk distance ($4.00 risk on 0.02 lot)
            style="intraday",
            symbol="XAUUSDm"
        )
        self.assertTrue(res["approved"])
        self.assertGreaterEqual(res["lots"], 0.02, "Intraday trade must have at least 0.02 lots for partial scaling.")

    def test_intraday_milestone_management_sequence(self):
        """
        Tests the 3 Intraday Milestones:
        1. Below 50% TP distance: NO trailing, NO breakeven move.
        2. At 50% TP distance: Move SL to Cost-Covered Breakeven.
        3. At 80% TP distance: Book 50% partial profit (0.01 lot of 0.02).
        4. After 80%: No trailing stop hunting, hold risk-free runner for 100% TP!
        """
        # Trade Setup: BUY @ 2700.0, SL @ 2690.0 (risk 10), TP @ 2720.0 (reward 20)
        # 50% TP progress = 2710.0 (+10 move)
        # 80% TP progress = 2716.0 (+16 move)
        # 100% TP target  = 2720.0 (+20 move)

        ticket = 999
        self.tm.register_trade(
            ticket=ticket,
            style="intraday",
            entry_price=2700.0,
            sl=2690.0,
            tp=2720.0,
            side="BUY",
            volume=0.02
        )

        # Milestone 0: At 2706.0 (only 30% progress to TP)
        # Must NOT move SL or trail
        df_30pct = pd.DataFrame([
            {"close": 2700.0, "high": 2701.0, "low": 2699.0, "open": 2700.0, "timestamp": 1000},
            {"close": 2702.0, "high": 2703.0, "low": 2701.0, "open": 2702.0, "timestamp": 1010},
            {"close": 2704.0, "high": 2705.0, "low": 2703.0, "open": 2704.0, "timestamp": 1020},
            {"close": 2705.0, "high": 2706.0, "low": 2704.0, "open": 2705.0, "timestamp": 1030},
            {"close": 2706.0, "high": 2707.0, "low": 2705.0, "open": 2706.0, "timestamp": 1040},
        ])
        pos_30pct = [{
            "ticket": ticket,
            "side": "BUY",
            "symbol": "XAUUSDm",
            "open_price": 2700.0,
            "sl": 2690.0,
            "tp": 2720.0,
            "volume": 0.02,
            "profit": 12.0,
            "comment": "AI Engine INTRADAY"
        }]
        actions_0 = self.tm.evaluate_candle_close(pos_30pct, df_30pct, current_spread=0.25, rolling_avg_spread=0.25, atr_14=2.0)
        # No SL modify before 50%
        modify_actions = [a for a in actions_0 if a["action"] == "modify_sl"]
        self.assertEqual(len(modify_actions), 0, "Must not move SL or trail before 50% TP distance.")

        # Milestone 1: At 2710.50 (52% progress to TP) -> Must trigger Cost-Covered Breakeven
        df_50pct = df_30pct.copy()
        df_50pct.iloc[-1, df_50pct.columns.get_loc("close")] = 2710.50
        df_50pct.iloc[-1, df_50pct.columns.get_loc("timestamp")] = 1050
        pos_50pct = [{
            "ticket": ticket,
            "side": "BUY",
            "symbol": "XAUUSDm",
            "open_price": 2700.0,
            "sl": 2690.0,
            "tp": 2720.0,
            "volume": 0.02,
            "profit": 21.0,
            "comment": "AI Engine INTRADAY"
        }]
        actions_1 = self.tm.evaluate_candle_close(pos_50pct, df_50pct, current_spread=0.25, rolling_avg_spread=0.25, atr_14=2.0)
        be_actions = [a for a in actions_1 if a["action"] == "modify_sl"]
        self.assertTrue(len(be_actions) > 0, "Expected Breakeven SL action at 50% progress to TP.")
        new_sl = be_actions[0]["new_sl"]
        self.assertGreater(new_sl, 2700.0, "Breakeven SL must be cost-covered above entry price.")

        # Update state with BE
        self.tm.managed_trades[ticket]["breakeven_set"] = True
        self.tm.managed_trades[ticket]["current_sl"] = new_sl

        # Milestone 2: At 2716.50 (82% progress to TP) -> Must trigger 50% partial profit booking
        df_80pct = df_50pct.copy()
        df_80pct.iloc[-1, df_80pct.columns.get_loc("close")] = 2716.50
        df_80pct.iloc[-1, df_80pct.columns.get_loc("timestamp")] = 1060
        pos_80pct = [{
            "ticket": ticket,
            "side": "BUY",
            "symbol": "XAUUSDm",
            "open_price": 2700.0,
            "sl": new_sl,
            "tp": 2720.0,
            "volume": 0.02,
            "profit": 33.0,
            "comment": "AI Engine INTRADAY"
        }]
        actions_2 = self.tm.evaluate_candle_close(pos_80pct, df_80pct, current_spread=0.25, rolling_avg_spread=0.25, atr_14=2.0)
        partial_actions = [a for a in actions_2 if a["action"] == "partial_close"]
        self.assertTrue(len(partial_actions) > 0, "Expected 50% partial profit close at 80% progress to TP.")
        self.assertEqual(partial_actions[0]["volume"], 0.01, "Expected 0.01 lot partial close on 0.02 position.")

        # Milestone 3: After partial booking (80%+ progress), trailing is DISABLED
        # Remaining runner must hold with no trailing actions until full 100% TP
        self.tm.managed_trades[ticket]["partial_closed"] = True
        df_95pct = df_80pct.copy()
        df_95pct.iloc[-1, df_95pct.columns.get_loc("close")] = 2719.00
        df_95pct.iloc[-1, df_95pct.columns.get_loc("timestamp")] = 1070
        pos_runner = [{
            "ticket": ticket,
            "side": "BUY",
            "symbol": "XAUUSDm",
            "open_price": 2700.0,
            "sl": new_sl,
            "tp": 2720.0,
            "volume": 0.01,
            "profit": 19.0,
            "comment": "AI Engine INTRADAY"
        }]
        actions_3 = self.tm.evaluate_candle_close(pos_runner, df_95pct, current_spread=0.25, rolling_avg_spread=0.25, atr_14=2.0)
        trail_actions = [a for a in actions_3 if a["action"] == "modify_sl"]
        self.assertEqual(len(trail_actions), 0, "Trailing must be disabled after 80% partial profit; runner holds for TP.")

    def test_order_block_confluence_in_mtf_pipeline(self):
        """Tests that H4 Order Block proximity is recognized and added as an institutional confluence."""
        # Create mock DataFrames
        df_d1 = pd.DataFrame([{"close": 2700.0, "open": 2690.0, "high": 2710.0, "low": 2685.0, "volume": 100, "time": 1000 + (i*86400)} for i in range(20)])
        
        # Build H4 candles with a clear Demand Zone (down candle before impulse)
        h4_candles = []
        for i in range(15):
            h4_candles.append({"close": 2680.0 + i, "open": 2680.0 + i - 1, "high": 2682.0 + i, "low": 2678.0 + i, "volume": 100, "time": 1000 + (i*14400)})
        # Down candle at index 12 (the Order Block base)
        h4_candles[12] = {"close": 2690.0, "open": 2695.0, "high": 2696.0, "low": 2688.0, "volume": 200, "time": 1000 + (12*14400)}
        # Massive impulse candle at index 13
        h4_candles[13] = {"close": 2720.0, "open": 2692.0, "high": 2722.0, "low": 2691.0, "volume": 500, "time": 1000 + (13*14400)}
        h4_candles[14] = {"close": 2718.0, "open": 2719.0, "high": 2721.0, "low": 2715.0, "volume": 200, "time": 1000 + (14*14400)}
        df_h4 = pd.DataFrame(h4_candles)

        from app.data.market_data import detect_h4_supply_demand_zones
        zones = detect_h4_supply_demand_zones(df_h4, current_price=2718.0)
        self.assertTrue(len(zones["demand_zones"]) > 0, "Expected at least 1 H4 Demand Order Block detected.")
        self.assertIsNotNone(zones["nearest_demand"])


if __name__ == "__main__":
    unittest.main()
