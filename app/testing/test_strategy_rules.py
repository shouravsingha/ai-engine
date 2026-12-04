"""
Unit tests for Gemini Brain parsing, Rules Engine vetoes, and Strategy Layer setups.
"""

import unittest
import pandas as pd
import numpy as np

from app.strategy.rules_engine import RulesEngine
from app.strategy.strategy_layer import StrategyLayer
from app.core.gemini_brain import GeminiBrain
from app.data.market_data import analyze_d1_bias_and_liquidity, detect_h4_supply_demand_zones


class TestRulesEngine(unittest.TestCase):
    def setUp(self):
        self.rules = RulesEngine()

    def test_round_number_detection(self):
        self.assertTrue(self.rules.is_round_number(2700.00))
        self.assertTrue(self.rules.is_round_number(2700.50))
        self.assertTrue(self.rules.is_round_number(2700.08))  # within buffer
        self.assertFalse(self.rules.is_round_number(2700.27))

    def test_round_number_sl_adjustment(self):
        # BUY SL at 2700.00 should be nudged down
        adj_sl = self.rules.adjust_sl_away_from_round_number(2700.00, "BUY")
        self.assertLess(adj_sl, 2700.00)
        self.assertFalse(self.rules.is_round_number(adj_sl))

    def test_veto_htf_conflict(self):
        proposal = {
            "bias": "BUY",
            "setup_type": "TREND_PULLBACK",
            "entry": 2720.0,
            "sl": 2715.0,
            "tp": 2730.0,
            "confluences": ["EMA20", "VWAP", "Trend"]
        }
        res = self.rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BEARISH",  # conflicts with BUY
            current_price=2720.0,
            current_spread=0.25,
            atr_14=2.0
        )
        self.assertFalse(res["approved"])
        self.assertIn("HTF VETO", res["reason"])

    def test_veto_insufficient_confluences(self):
        proposal = {
            "bias": "BUY",
            "setup_type": "TREND_PULLBACK",
            "entry": 2720.0,
            "sl": 2715.0,
            "tp": 2730.0,
            "confluences": ["EMA20"]  # only 1, needs >= 3
        }
        res = self.rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BULLISH",
            current_price=2720.0,
            current_spread=0.25,
            atr_14=2.0
        )
        self.assertFalse(res["approved"])
        self.assertIn("CONFLUENCE VETO", res["reason"])

    def test_auto_fit_low_rrr(self):
        # Risk = 2720 - 2716 = 4.0; Reward originally = 2724 - 2720 = 4.0 (1:1.0 < 1:1.2 min)
        # Rules engine auto-fits TP to ensure minimum 1.2R quick scalp target
        proposal = {
            "bias": "BUY",
            "setup_type": "TREND_PULLBACK",
            "entry": 2720.0,
            "sl": 2716.0,
            "tp": 2724.0,
            "confluences": ["EMA20", "VWAP", "Trend"]
        }
        res = self.rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BULLISH",
            current_price=2720.0,
            current_spread=0.25,
            atr_14=2.0
        )
        self.assertTrue(res["approved"])
        self.assertEqual(res["rrr"], 1.2)
        expected_tp = round(proposal["entry"] + (res["risk_dist"] * 1.2), 2)
        self.assertEqual(res["tp"], expected_tp)

    def test_approved_valid_proposal(self):
        proposal = {
            "bias": "BUY",
            "setup_type": "TREND_PULLBACK",
            "entry": 2720.0,
            "sl": 2716.20,
            "tp": 2728.0,
            "confluences": ["EMA20 Dynamic Support", "VWAP Alignment", "M15 Bullish Structure"]
        }
        res = self.rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BULLISH",
            current_price=2720.0,
            current_spread=0.25,
            atr_14=2.0
        )
        self.assertTrue(res["approved"], f"Expected pass, got: {res}")


class TestStrategyLayer(unittest.TestCase):
    def setUp(self):
        self.strat = StrategyLayer()

    def _make_candles(self, n=30, base=2700.0, trend=1.0):
        rows = []
        p = base
        for i in range(n):
            p += trend * 0.5
            rows.append({
                "open": p - 0.2, "high": p + 0.6, "low": p - 0.4, "close": p + 0.1, "tick_volume": 100
            })
        return pd.DataFrame(rows)

    def test_htf_bias_evaluation(self):
        df_h1 = self._make_candles(30, base=2600.0, trend=2.0)
        df_m15 = self._make_candles(30, base=2650.0, trend=1.5)
        bias_res = self.strat.evaluate_htf_bias(df_h1, df_m15)
        self.assertIn(bias_res["bias"], ["BULLISH", "BEARISH", "NEUTRAL"])

    def test_d1_bias_and_liquidity_sweep(self):
        # Create D1 candles where yesterday's high is 60900.0
        rows = [
            {"open": 60000.0, "high": 60500.0, "low": 59800.0, "close": 60400.0, "tick_volume": 100},
            {"open": 60400.0, "high": 60900.0, "low": 60200.0, "close": 60700.0, "tick_volume": 100},  # Prev Day: PDH=60900
            {"open": 60700.0, "high": 60950.0, "low": 60600.0, "close": 60800.0, "tick_volume": 100},  # Today: Swept 60900, closed 60800
        ]
        df_d1 = pd.DataFrame(rows)
        res = analyze_d1_bias_and_liquidity(df_d1, current_price=60800.0)
        
        self.assertEqual(res["pdh"], 60900.0)
        self.assertEqual(res["pdl"], 60200.0)
        self.assertTrue(res["swept_pdh"])
        self.assertEqual(res["liquidity_status"], "PDH_SWEPT_REVERSAL")
        self.assertEqual(res["bias"], "BEARISH")

    def test_h4_supply_demand_detection(self):
        # Create H4 candles with an unmitigated demand zone
        rows = []
        p = 60000.0
        # Base candles
        for _ in range(5):
            rows.append({"open": p, "high": p + 100, "low": p - 50, "close": p + 20, "tick_volume": 100})
            p += 20
        # Down candle before massive impulse (The Order Block / Demand base)
        rows.append({"open": p, "high": p + 30, "low": p - 100, "close": p - 80, "tick_volume": 100})
        # Massive impulse candle (> 1500 move)
        rows.append({"open": p - 80, "high": p + 2000, "low": p - 90, "close": p + 1950, "tick_volume": 500})
        # Subsequent candles staying above
        p = p + 1950
        for _ in range(5):
            rows.append({"open": p, "high": p + 100, "low": p - 50, "close": p + 50, "tick_volume": 100})
            p += 50
            
        df_h4 = pd.DataFrame(rows)
        res = detect_h4_supply_demand_zones(df_h4, current_price=p)
        
        self.assertGreater(len(res["demand_zones"]), 0)
        self.assertIsNotNone(res["nearest_demand"])
        self.assertEqual(res["nearest_demand"]["type"], "DEMAND")

    def test_h1_trend_and_fvg_analysis(self):
        # Create H1 dataframe with Bullish FVG
        rows = [
            {"open": 60000.0, "high": 60100.0, "low": 59950.0, "close": 60050.0, "tick_volume": 100},  # Bar i-2: High=60100
            {"open": 60050.0, "high": 60500.0, "low": 60040.0, "close": 60480.0, "tick_volume": 200},  # Impulse
            {"open": 60480.0, "high": 60550.0, "low": 60250.0, "close": 60450.0, "tick_volume": 150},  # Bar i: Low=60250 (> High 60100)
        ]
        # Pad to 20 bars
        full_rows = [{"open": 59900.0, "high": 60000.0, "low": 59800.0, "close": 59950.0, "tick_volume": 100} for _ in range(18)] + rows
        df_h1 = pd.DataFrame(full_rows)

        res = self.strat.analyze_h1_trend_and_fvg(df_h1, current_price=60450.0)
        self.assertEqual(res["trend"], "BULLISH")
        self.assertIsNotNone(res["bullish_fvg"])
        self.assertGreater(res["bullish_fvg"]["gap_size"], 0)

    def test_m15_breakout_and_reversal_detection(self):
        # Create M15 dataframe with a liquidity sweep reversal (CHoCH)
        # detect_swing_highs lookback=2 needs 2 bars on each side
        rows = []
        p = 60000.0
        for _ in range(10):
            rows.append({"open": p, "high": p + 50, "low": p - 50, "close": p + 10, "tick_volume": 100})
            p += 10
        # Swing high at index 10 (High=60350.0, higher than 2 bars before and 2 bars after)
        rows.append({"open": p, "high": 60350.0, "low": p - 30, "close": p + 20, "tick_volume": 100})
        # 2 bars following swing high to confirm it
        rows.append({"open": p - 20, "high": 60200.0, "low": p - 50, "close": p - 30, "tick_volume": 100})
        rows.append({"open": p - 30, "high": 60180.0, "low": p - 60, "close": p - 40, "tick_volume": 100})
        # Current bar sweeps above swing high 60350.0 (High=60370.0) but closes below at 60330.0
        rows.append({"open": p - 40, "high": 60370.0, "low": p - 50, "close": 60330.0, "tick_volume": 200})

        df_m15 = pd.DataFrame(rows)
        res = self.strat.analyze_m15_breakout_and_reversals(df_m15, current_price=60330.0)

        self.assertEqual(res["structure_state"], "SWEEP_REVERSAL_BEARISH")
        self.assertEqual(res["choch"], "BEARISH_CHOCH")
        self.assertEqual(res["bias"], "SELL")

    def test_m5_confirmation_displacement_and_fvg(self):
        # Create M5 candles with a strong bullish displacement candle
        rows = []
        p = 60000.0
        for _ in range(15):
            rows.append({"open": p, "high": p + 20, "low": p - 20, "close": p + 5, "tick_volume": 100})
            p += 5
        # Displacement candle: huge body > ATR * 0.7
        rows.append({"open": p, "high": p + 300, "low": p - 10, "close": p + 280, "tick_volume": 500})
        # Next bar
        rows.append({"open": p + 280, "high": p + 310, "low": p + 270, "close": p + 290, "tick_volume": 200})
        
        df_m5 = pd.DataFrame(rows)
        res = self.strat.evaluate_m5_confirmation(df_m5, expected_bias="BUY", current_price=p + 290)
        self.assertTrue(res["confirmed"])
        self.assertIn("BULLISH_DISPLACEMENT", res["displacement_type"])

    def test_m1_precision_trigger_rejection_wick(self):
        # Create M1 candles with a lower rejection wick for BUY
        rows = []
        p = 60000.0
        for _ in range(12):
            rows.append({"open": p, "high": p + 10, "low": p - 10, "close": p + 2, "tick_volume": 50})
            p += 2
        # Rejection wick candle: lower wick >= body * 0.8
        rows.append({"open": p + 10, "high": p + 15, "low": p - 40, "close": p + 8, "tick_volume": 150})
        df_m1 = pd.DataFrame(rows)

        res = self.strat.evaluate_m1_precision_trigger(df_m1, expected_bias="BUY", current_price=p + 8)
        self.assertTrue(res["triggered"])
        self.assertIn("M1_BULLISH_REJECTION", res["trigger_type"])
        self.assertLess(res["suggested_sl"], p + 8)

    def test_scan_mtf_master_pipeline(self):
        # Construct synthetic data across D1, H4, H1, M15, M5, M1
        # D1: Bullish expansion
        df_d1 = pd.DataFrame([
            {"open": 58000.0, "high": 59000.0, "low": 57800.0, "close": 58900.0, "tick_volume": 100},
            {"open": 58900.0, "high": 59500.0, "low": 58800.0, "close": 59400.0, "tick_volume": 100},
            {"open": 59400.0, "high": 60500.0, "low": 59300.0, "close": 60200.0, "tick_volume": 100},
        ])
        # H4: Normal base candles (no supply zone nearby)
        h4_rows = [{"open": 59000.0 + i*50, "high": 59050.0 + i*50, "low": 58950.0 + i*50, "close": 59020.0 + i*50, "tick_volume": 100} for i in range(25)]
        df_h4 = pd.DataFrame(h4_rows)

        # H1: Bullish trend with EMA20 > EMA50
        h1_rows = [{"open": 59500.0 + i*30, "high": 59540.0 + i*30, "low": 59480.0 + i*30, "close": 59520.0 + i*30, "tick_volume": 100} for i in range(50)]
        df_h1 = pd.DataFrame(h1_rows)

        # M15: Bullish breakout
        m15_rows = [{"open": 60000.0 + i*10, "high": 60030.0 + i*10, "low": 59980.0 + i*10, "close": 60020.0 + i*10, "tick_volume": 100} for i in range(25)]
        df_m15 = pd.DataFrame(m15_rows)

        # M5: Has displacement candle
        m5_rows = [{"open": 60200.0 + i*5, "high": 60215.0 + i*5, "low": 60190.0 + i*5, "close": 60210.0 + i*5, "tick_volume": 100} for i in range(20)]
        # Add displacement
        p_last = m5_rows[-1]["close"]
        m5_rows.append({"open": p_last, "high": p_last + 150, "low": p_last - 5, "close": p_last + 140, "tick_volume": 300})
        m5_rows.append({"open": p_last + 140, "high": p_last + 160, "low": p_last + 130, "close": p_last + 150, "tick_volume": 150})
        df_m5 = pd.DataFrame(m5_rows)

        # M1: Has rejection wick
        m1_rows = [{"open": 60300.0 + i*2, "high": 60310.0 + i*2, "low": 60295.0 + i*2, "close": 60305.0 + i*2, "tick_volume": 50} for i in range(20)]
        p_m1 = m1_rows[-1]["close"]
        # Rejection wick bar
        m1_rows.append({"open": p_m1 + 5, "high": p_m1 + 10, "low": p_m1 - 30, "close": p_m1 + 4, "tick_volume": 200})
        df_m1 = pd.DataFrame(m1_rows)

        live_price = m1_rows[-1]["close"]
        candidates = self.strat.scan_mtf_master_pipeline(
            df_d1=df_d1,
            df_h4=df_h4,
            df_h1=df_h1,
            df_m15=df_m15,
            df_m5=df_m5,
            df_m1=df_m1,
            current_price=live_price,
            style="scalp"
        )

        self.assertGreater(len(candidates), 0)
        c = candidates[0]
        self.assertEqual(c["bias"], "BUY")
        self.assertIn("MTF_", c["setup_type"])
        self.assertLess(c["sl"], c["entry"])
        self.assertGreater(c["tp"], c["entry"])
        self.assertGreaterEqual(len(c["confluences"]), 5)


if __name__ == "__main__":
    unittest.main()
