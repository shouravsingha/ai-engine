"""
Unit tests for Position Sizer
Validates lot sizing, rounding down, and max risk caps.
"""

import unittest
from app.trading.position_sizer import PositionSizer


class TestPositionSizer(unittest.TestCase):
    def setUp(self):
        self.sizer = PositionSizer()

    def test_scalp_sizing_standard(self):
        # Equity = $10,000, 1.25% risk = $125.00
        # Gold entry 2700.0, SL 2697.5 (risk_dist = $2.50)
        # 1 lot loss = 2.50 * 100 = $250.00
        # Target lots = 125 / 250 = 0.50 lots
        res = self.sizer.calculate_lots(
            account_equity=10000.0,
            entry=2700.0,
            sl=2697.5,
            style="scalp"
        )
        self.assertTrue(res["approved"])
        self.assertEqual(res["lots"], 0.50)
        self.assertAlmostEqual(res["dollar_risk"], 125.0, places=1)

    def test_round_down_to_step(self):
        # Equity = $5,000, 1.25% risk = $62.50
        # Target raw lots = 62.50 / 220 = 0.284 -> must round down to 0.28, never up to 0.29
        res = self.sizer.calculate_lots(
            account_equity=5000.0,
            entry=2700.0,
            sl=2697.8,  # risk_dist = 2.20 -> 1 lot loss = $220. 1.25% = $62.50
            style="scalp"
        )
        self.assertTrue(res["approved"])
        self.assertEqual(res["lots"], 0.28)
        self.assertLessEqual(res["dollar_risk"], 62.50)

    def test_micro_account_rejection_if_exceeds_max(self):
        # Equity = $20.00, Max scalp risk 0.5% = $0.10
        # When minimum lot 0.01 risks $20.00, exceeding effective micro cap ($15.00)
        # Position sizer MUST reject the trade.
        res = self.sizer.calculate_lots(
            account_equity=20.0,
            entry=2700.0,
            sl=2680.0,  # $20.00 risk = $20.00 loss on 0.01 lot > $15.00 cap
            style="scalp"
        )
        self.assertFalse(res["approved"])
        self.assertIn("Risk ceiling exceeded", res["reason"])

    def test_btc_sizing(self):
        # BTCUSDm: contract_size = 1.0
        # Equity = $1,000, 1.25% risk = $12.50
        # Entry = 60,000.0, SL = 59,600.0 (risk_dist = $400)
        # 1 lot loss = $400 * 1.0 = $400.00
        # Target lots = $12.50 / $400 = 0.03125 -> rounds down to 0.03 lots
        # Dollar risk on 0.03 lots = 0.03 * 400 = $12.00 <= $12.50
        res = self.sizer.calculate_lots(
            account_equity=1000.0,
            entry=60000.0,
            sl=59600.0,
            style="scalp",
            symbol="BTCUSDm",
            contract_size=1.0
        )
        self.assertTrue(res["approved"])
        self.assertEqual(res["lots"], 0.03)
        self.assertEqual(res["dollar_risk"], 12.0)


if __name__ == "__main__":
    unittest.main()
