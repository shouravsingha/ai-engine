"""
Unit and integration tests for Replay Engine and Monte Carlo
"""

import unittest
import pandas as pd
import numpy as np

from app.testing.replay_engine import ReplayEngine


class TestReplayEngine(unittest.TestCase):
    def setUp(self):
        self.engine = ReplayEngine(initial_capital=10000.0)

    def _generate_synthetic_m5(self, n=120):
        rows = []
        p = 2700.0
        for i in range(n):
            # Bullish trend with retracements
            drift = 0.4 if (i % 10) < 7 else -0.3
            p += drift + np.random.normal(0, 0.2)
            rows.append({
                "timestamp": 1700000000 + (i * 300),
                "open": p - 0.2,
                "high": p + 0.8,
                "low": p - 0.5,
                "close": p + 0.1,
                "tick_volume": 150
            })
        return pd.DataFrame(rows)

    def test_replay_execution_lifecycle(self):
        df_m5 = self._generate_synthetic_m5(n=120)
        res = self.engine.run_replay(df_m5)
        self.assertIn("total_trades", res)
        self.assertIn("final_capital", res)
        self.assertIn("max_drawdown_pct", res)


if __name__ == "__main__":
    unittest.main()
