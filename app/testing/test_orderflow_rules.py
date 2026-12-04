"""
Unit tests for Order Flow Engine and Rules Engine Auto-Fit Structural SL
"""

import unittest
import pandas as pd
import numpy as np

from app.data.orderflow_engine import OrderFlowEngine
from app.strategy.rules_engine import RulesEngine
from app.strategy.strategy_layer import StrategyLayer
from app.config import cfg


class TestOrderFlowAndAutoFitRules(unittest.TestCase):
    def setUp(self):
        self.of = OrderFlowEngine()
        self.rules = RulesEngine()

    def test_candle_delta_calculation(self):
        candles = [
            {"open": 100.0, "high": 105.0, "low": 99.0, "close": 104.0, "tick_volume": 100},
            {"open": 104.0, "high": 108.0, "low": 103.0, "close": 107.0, "tick_volume": 150},
            {"open": 107.0, "high": 107.5, "low": 101.0, "close": 102.0, "tick_volume": 200},
        ]
        df = pd.DataFrame(candles)
        df_res = self.of.compute_candle_delta(df)
        self.assertIn("buy_vol", df_res.columns)
        self.assertIn("sell_vol", df_res.columns)
        self.assertIn("delta", df_res.columns)
        self.assertIn("cvd", df_res.columns)

        # Bullish candle close near high should have positive delta
        self.assertGreater(df_res.iloc[0]["delta"], 0)
        # Bearish candle close near low should have negative delta
        self.assertLess(df_res.iloc[2]["delta"], 0)

    def test_bullish_absorption(self):
        # 6 candles: price drops or stays flat, but CVD surges due to aggressive limit absorbing
        candles = [
            {"open": 100.0, "high": 102.0, "low": 98.0, "close": 99.0, "tick_volume": 100},
            {"open": 99.0, "high": 100.0, "low": 97.0, "close": 98.0, "tick_volume": 120},
            {"open": 98.0, "high": 99.0, "low": 96.0, "close": 97.0, "tick_volume": 200},
            {"open": 97.0, "high": 98.0, "low": 95.0, "close": 96.0, "tick_volume": 300},
            {"open": 96.0, "high": 97.0, "low": 94.0, "close": 95.0, "tick_volume": 400},
            {"open": 95.0, "high": 96.0, "low": 93.0, "close": 94.5, "tick_volume": 500},
        ]
        df = pd.DataFrame(candles)
        df_res = self.of.compute_candle_delta(df)
        # Manually verify or inject strong positive CVD divergence
        df_res.at[5, "cvd"] = df_res.iloc[0]["cvd"] + 120.0
        abs_res = self.of.detect_absorption(df_res, lookback=5)
        self.assertTrue(abs_res["detected"])
        self.assertEqual(abs_res["absorption"], "BULLISH_ABSORPTION")

    def test_stacked_imbalance(self):
        # High buying pressure candle
        candles = [
            {"open": 100.0, "high": 110.0, "low": 99.9, "close": 109.8, "tick_volume": 1000}
        ]
        df = pd.DataFrame(candles)
        df_res = self.of.compute_candle_delta(df)
        imb = self.of.detect_stacked_imbalance(df_res)
        self.assertEqual(imb["imbalance"], "BUYING_IMBALANCE")
        self.assertGreaterEqual(imb["ratio"], 2.5)

    def test_rules_engine_auto_stretch_structural_sl(self):
        """
        Verifies that when adjusting SL above swing high for a SELL trade,
        the Rules Engine AUTO-STRETCHES TP to match 1.2R instead of throwing STRUCTURE SL VETO!
        """
        proposal = {
            "bias": "SELL",
            "setup_type": "MTF_SCALP_PIPELINE",
            "entry": 61200.0,
            "sl": 61250.0,  # Proposed tight SL
            "tp": 61140.0,  # Proposed quick TP ($60 reward vs $50 risk)
            "confluences": ["D1 Bearish", "H1 Trend Bearish", "M15 Structure", "M5 Conf", "M1 Trig"]
        }
        # Swing high is at 61350.0 (wide stop: $150 away)
        # Old behavior: RRR would drop to 60 / 150 = 0.40 -> STRUCTURE SL VETO!
        # New behavior: TP auto-stretches to 61200 - (150 * 1.2) = 61020 -> APPROVED!
        res = self.rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BEARISH",
            current_price=61200.0,
            current_spread=6.4,
            atr_14=60.0,
            swing_high=61350.0,
            symbol="BTCUSDm"
        )
        self.assertTrue(res["approved"], f"Expected approved with auto-stretch, got: {res}")
        self.assertEqual(res["rrr"], 1.2)
        self.assertGreater(res["sl"], 61350.0)  # SL placed above swing high with buffer
        self.assertLess(res["tp"], 61200.0)      # TP stretched to match 1.2R
        self.assertEqual(res["tp"], round(61200.0 - (res["risk_dist"] * 1.2), 2))

    def test_orderflow_contra_signal_vetoed_by_rules_engine(self):
        """Opposing OrderFlow tags or CONTRA alignment must be vetoed by RulesEngine."""
        proposal = {
            "bias": "SELL",
            "setup_type": "FVG_MITIGATION",
            "entry": 57000.0,
            "sl": 57200.0,
            "tp": 56600.0,
            "confluences": [
                "HTF Bearish Bias (BEARISH)",
                "Bearish FVG Mitigated",
                "OrderFlow: Stacked Buy Imbalance (19.0x buyers dominating)"
            ],
            "orderflow_alignment": "CONTRA",
            "orderflow_reason": "OrderFlow contradicts SELL"
        }
        res = self.rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BEARISH",
            current_price=57000.0,
            current_spread=6.4,
            atr_14=150.0,
            symbol="BTCUSDm"
        )
        self.assertFalse(res["approved"])
        self.assertIn("ORDERFLOW VETO", res["reason"])

    def test_strategy_layer_filters_contra_orderflow(self):
        """StrategyLayer must never attach opposing OrderFlow and must drop pure CONTRA setups."""
        strat = StrategyLayer()
        # 6 strong bullish buying candles (strong positive delta + buying imbalance)
        candles = []
        p = 3650.0
        for i in range(8):
            candles.append({
                "open": p,
                "high": p + 4.0,
                "low": p - 0.1,
                "close": p + 3.9,
                "tick_volume": 500
            })
            p += 3.5
        df = pd.DataFrame(candles)
        sell_cand = [{
            "setup_type": "FVG_MITIGATION",
            "bias": "SELL",
            "entry": p,
            "sl": p + 3.0,
            "tp": p - 6.0,
            "confluences": ["HTF Bearish Bias", "Bearish FVG Mitigated", "Equilibrium Defense"]
        }]
        kept = strat._enrich_and_filter_orderflow(sell_cand, df)
        self.assertEqual(len(kept), 0, "Expected SELL candidate to be filtered out against strong BUY OrderFlow.")

    def test_breakout_retest_sl_stays_zone_anchored(self):
        """BREAKOUT_RETEST must keep its structural retest SL instead of stretching to 60-bar swing extreme."""
        proposal = {
            "bias": "BUY",
            "setup_type": "BREAKOUT_RETEST",
            "entry": 3660.0,
            "sl": 3657.20,  # $2.80 risk
            "tp": 3665.60,
            "confluences": ["HTF Bullish", "Breakout above 3659", "Retest hold"]
        }
        res = self.rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BULLISH",
            current_price=3660.0,
            current_spread=0.20,
            atr_14=7.0,
            swing_low=3632.0,  # $28 away
            symbol="XAUUSDm"
        )
        self.assertTrue(res["approved"])
        self.assertAlmostEqual(res["sl"], 3657.20, places=2)


if __name__ == "__main__":
    unittest.main()
