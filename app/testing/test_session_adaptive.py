"""
Unit Tests for Session-Adaptive Routing and All 4 Institutional Entry Models.
Verifies:
1. Setup 1 (Sniper Confirmation Entry)
2. Setup 2 (FVG 50% Mitigation Entry)
3. Setup 3 (Breakout & Retest Entry)
4. Setup 4 (Liquidity Sweep Reversal Entry)
5. Session-Adaptive candidate ranking for Gold and BTC across London, Asian, and NY Overlap.
"""

import unittest
import pandas as pd
import numpy as np

from app.strategy.strategy_layer import StrategyLayer
from app.config import cfg


class TestSessionAdaptiveAndEntryModels(unittest.TestCase):
    def setUp(self):
        self.strategy = StrategyLayer()

    def test_setup2_fvg_mitigation_bullish(self):
        """Test bullish FVG 50% equilibrium mitigation entry."""
        # Create candles where bar 1 has low 2000, bar 2 creates a gap (low 2030), bar 3 tests 2015
        candles = [
            {"open": 1990, "high": 2005, "low": 1988, "close": 2000},
            {"open": 2000, "high": 2010, "low": 1998, "close": 2008},
            {"open": 2008, "high": 2025, "low": 2005, "close": 2020},  # bar -3 (high = 2025)
            {"open": 2020, "high": 2045, "low": 2028, "close": 2040},  # displacement
            {"open": 2040, "high": 2055, "low": 2035, "close": 2050},  # bar -1 (low = 2035) -> gap 2025 to 2035
            {"open": 2050, "high": 2052, "low": 2029, "close": 2031},  # current bar mitigates into gap
            {"open": 2031, "high": 2036, "low": 2028, "close": 2032},
            {"open": 2032, "high": 2035, "low": 2027, "close": 2030},
        ]
        df = pd.DataFrame(candles)
        setup = self.strategy.check_fvg_limit_mitigation(df, htf_bias="BULLISH", atr_14=5.0)
        self.assertIsNotNone(setup)
        self.assertEqual(setup["setup_type"], "FVG_MITIGATION")
        self.assertEqual(setup["bias"], "BUY")
        self.assertLess(setup["sl"], setup["entry"])
        self.assertGreater(setup["tp"], setup["entry"])

    def test_setup3_breakout_retest_bullish(self):
        """Test bullish breakout of prior swing high with retest hold."""
        candles = []
        for i in range(15):
            candles.append({"open": 2000, "high": 2010, "low": 1995, "close": 2005})
        # Prior high was 2010. Breakout candle to 2025. Retest candle holding at 2010-2012.
        candles.append({"open": 2005, "high": 2025, "low": 2004, "close": 2020})
        candles.append({"open": 2020, "high": 2022, "low": 2010, "close": 2015})
        df = pd.DataFrame(candles)

        setup = self.strategy.check_breakout_retest(df, htf_bias="BULLISH", atr_14=4.0)
        self.assertIsNotNone(setup)
        self.assertEqual(setup["setup_type"], "BREAKOUT_RETEST")
        self.assertEqual(setup["bias"], "BUY")

    def test_setup4_liquidity_sweep_bearish(self):
        """Test BSL liquidity sweep reversal (Judas Swing)."""
        candles = []
        for i in range(25):
            candles.append({"open": 2000, "high": 2020, "low": 1990, "close": 2010})
        # Prior high was 2020. Current candle spikes to 2025, closes back down at 2008 with long upper wick
        candles.append({"open": 2010, "high": 2025, "low": 2005, "close": 2008})
        df = pd.DataFrame(candles)

        setup = self.strategy.check_liquidity_sweep(df, htf_bias="BEARISH", atr_14=5.0)
        self.assertIsNotNone(setup)
        self.assertEqual(setup["setup_type"], "LIQUIDITY_SWEEP")
        self.assertEqual(setup["bias"], "SELL")

    def test_session_ranking_gold_london(self):
        """In Gold London session, LIQUIDITY_SWEEP must be ranked higher than BREAKOUT_RETEST."""
        candidates = [
            {"setup_type": "BREAKOUT_RETEST", "bias": "BUY", "entry": 2000},
            {"setup_type": "LIQUIDITY_SWEEP", "bias": "SELL", "entry": 2005},
            {"setup_type": "TREND_PULLBACK", "bias": "BUY", "entry": 2002},
        ]
        ranked = self.strategy.rank_candidates_by_session(candidates, session="LONDON", symbol="XAUUSDm")
        self.assertEqual(ranked[0]["setup_type"], "LIQUIDITY_SWEEP")

    def test_session_ranking_gold_ny_overlap(self):
        """In Gold NY Overlap, MTF_SCALP_PIPELINE (Sniper) must be ranked #1."""
        candidates = [
            {"setup_type": "BREAKOUT_RETEST", "bias": "BUY", "entry": 2000},
            {"setup_type": "MTF_SCALP_PIPELINE", "bias": "BUY", "entry": 2005},
            {"setup_type": "LIQUIDITY_SWEEP", "bias": "SELL", "entry": 2002},
        ]
        ranked = self.strategy.rank_candidates_by_session(candidates, session="NY_OVERLAP", symbol="XAUUSDm")
        self.assertEqual(ranked[0]["setup_type"], "MTF_SCALP_PIPELINE")

    def test_session_ranking_btc_asian(self):
        """In BTC Asian session, FVG_MITIGATION must be ranked #1."""
        candidates = [
            {"setup_type": "BREAKOUT_RETEST", "bias": "BUY", "entry": 60000},
            {"setup_type": "FVG_MITIGATION", "bias": "BUY", "entry": 60050},
            {"setup_type": "LIQUIDITY_SWEEP", "bias": "SELL", "entry": 60100},
        ]
        ranked = self.strategy.rank_candidates_by_session(candidates, session="ASIAN", symbol="BTCUSDm")
        self.assertEqual(ranked[0]["setup_type"], "FVG_MITIGATION")

    def test_session_ranking_btc_ny_overlap(self):
        """In BTC NY Overlap session, BREAKOUT_RETEST must be ranked #1."""
        candidates = [
            {"setup_type": "FVG_MITIGATION", "bias": "BUY", "entry": 60050},
            {"setup_type": "BREAKOUT_RETEST", "bias": "BUY", "entry": 60000},
            {"setup_type": "LIQUIDITY_SWEEP", "bias": "SELL", "entry": 60100},
        ]
        ranked = self.strategy.rank_candidates_by_session(candidates, session="NY_OVERLAP", symbol="BTCUSDm")
        self.assertEqual(ranked[0]["setup_type"], "BREAKOUT_RETEST")


if __name__ == "__main__":
    unittest.main()
