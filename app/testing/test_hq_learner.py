import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from app.config import cfg, CONFIG_PATH
from app.data.db_manager import DatabaseManager
from app.learning.analytics import AnalyticsEngine
from app.learning.hq_learner import HQLearner


class TestHQLearnerSystem(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="hq_test_")
        self.db_path = os.path.join(self.tmp_dir, "test_hq.db")
        self.cfg_path = os.path.join(self.tmp_dir, "config.yaml")
        shutil.copy2(CONFIG_PATH, self.cfg_path)

        self.db = DatabaseManager(db_path=self.db_path)
        self.analytics = AnalyticsEngine(self.db)
        self.hq = HQLearner(db=self.db, analytics=self.analytics, config_path=self.cfg_path)

        self._orig_be = cfg.trade_manager.scalp.be_trigger_r
        self._orig_atr_min = cfg.sl_tp.sl_structure_buffer_atr_min
        self._orig_tp_r = cfg.sl_tp.tp_default_r_scalp
        self._orig_q_enabled = cfg.learning.hq_bucket_quarantine_enabled
        self._orig_auto_apply = cfg.learning.hq_auto_apply

    def tearDown(self):
        cfg.trade_manager.scalp.be_trigger_r = self._orig_be
        cfg.sl_tp.sl_structure_buffer_atr_min = self._orig_atr_min
        cfg.sl_tp.tp_default_r_scalp = self._orig_tp_r
        cfg.learning.hq_bucket_quarantine_enabled = self._orig_q_enabled
        cfg.learning.hq_auto_apply = self._orig_auto_apply
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _insert_settled_trade(
        self,
        ticket: int,
        symbol: str,
        setup_type: str,
        session: str,
        entry: float,
        sl: float,
        profit: float,
        realized_r: float,
        status: str = "CLOSED_TP",
        mae: float = 0.0,
        mfe: float = 0.0,
        close_time: str = None,
    ):
        now_str = close_time or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self.db.get_connection() as conn:
            conn.execute("""
            INSERT INTO trades (
                ticket, symbol, side, volume, entry_price, stop_loss, take_profit,
                open_time, close_time, close_price, profit, realized_r, status,
                close_reason, setup_type, session, regime, mae, mfe
            ) VALUES (?, ?, 'BUY', 0.01, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'test', ?, ?, 'TREND', ?, ?)
            """, (
                ticket, symbol, entry, sl, entry + 2.0,
                now_str, now_str, entry + 1.0, profit, realized_r, status,
                setup_type, session, mae, mfe
            ))
            conn.commit()

    def test_r_normalized_mae_mfe_and_stale_filter(self):
        """Stale rows are ignored and BTC vs Gold MAE/MFE are normalized by SL risk distance."""
        # 10 BTC losses ($200 SL, $170 MFE -> 0.85R) + 10 Gold losses ($2 SL, $1.70 MFE -> 0.85R)
        for i in range(10):
            self._insert_settled_trade(
                1000 + i, "BTCUSDm", "FVG_MITIGATION", "CRYPTO_24_7",
                entry=50000.0, sl=49800.0, profit=-2.0, realized_r=-1.0,
                status="CLOSED_SL", mae=200.0, mfe=170.0
            )
            self._insert_settled_trade(
                2000 + i, "XAUUSDm", "FVG_MITIGATION", "Asia",
                entry=3600.0, sl=3598.0, profit=-2.0, realized_r=-1.0,
                status="CLOSED_SL", mae=2.0, mfe=1.70
            )
        # Add stale rows that must NOT pollute stats
        for i in range(5):
            self._insert_settled_trade(
                3000 + i, "XAUUSDm", "FVG_MITIGATION", "Asia",
                entry=3600.0, sl=3598.0, profit=0.0, realized_r=0.0,
                status="CLOSED_STALE", mae=0.0, mfe=0.0
            )

        sugg = self.analytics.suggest_threshold_adjustments(min_sample=20)
        self.assertTrue(sugg["ready"])
        self.assertEqual(sugg["sample_size"], 20)
        self.assertAlmostEqual(sugg["avg_loser_mfe_r"], 0.85, places=2)
        self.assertIn("LOSER REVERSAL PATTERN", sugg["recommendations"][0])

    def test_post_mortem_persistence_and_tight_sl_tag(self):
        """Post-mortem detects SL_TOO_TIGHT_VS_ATR and persists to SQLite."""
        pm = self.hq.record_trade_post_mortem(
            ticket=5206328622,
            symbol="XAUUSDm",
            side="SELL",
            entry=3648.58,
            sl=3650.27,
            tp=3644.16,
            exit_price=3650.91,
            pnl=-2.33,
            realized_r=-1.38,
            setup_type="FVG_MITIGATION",
            session="London",
            regime="CHOP",
            mae_price=0.16,
            mfe_price=0.0,
            atr_at_entry=3.67,
        )
        self.assertEqual(pm["verdict"], "SL_TOO_TIGHT_VS_ATR")
        self.assertIn("SL_TOO_TIGHT_VS_ATR", pm["tags"])

        saved = self.db.get_recent_post_mortems(limit=5)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["ticket"], 5206328622)

    def test_soft_bucket_quarantine_and_top_bucket_protection(self):
        """Bleeder bucket is quarantined across restarts while top bucket stays protected."""
        cfg.learning.hq_bucket_quarantine_enabled = True
        for i in range(16):
            # Winning Gold Asia BREAKOUT_RETEST bucket
            self._insert_settled_trade(
                4000 + i, "XAUUSDm", "BREAKOUT_RETEST", "Asia",
                entry=3600.0, sl=3597.0, profit=5.0, realized_r=1.6,
                status="CLOSED_TP"
            )
            # Losing Gold NY_Full TREND_PULLBACK bucket
            self._insert_settled_trade(
                5000 + i, "XAUUSDm", "TREND_PULLBACK", "NY_Full",
                entry=3600.0, sl=3597.0, profit=-3.0, realized_r=-1.0,
                status="CLOSED_SL"
            )

        res = self.hq.refresh_bucket_quarantines()
        self.assertEqual(res["active_count"], 1)
        self.assertIsNotNone(self.hq.is_bucket_quarantined("XAUUSDm", "TREND_PULLBACK", "NY_Full"))
        self.assertIsNone(self.hq.is_bucket_quarantined("XAUUSDm", "BREAKOUT_RETEST", "Asia"))

        # Reload HQLearner from DB -> quarantine must persist
        reloaded = HQLearner(db=self.db, analytics=self.analytics, config_path=self.cfg_path)
        self.assertIsNotNone(reloaded.is_bucket_quarantined("XAUUSDm", "TREND_PULLBACK", "NY_Full"))

    def test_proposal_apply_and_rollback_cycle(self):
        """Nightly audit creates bounded proposal; apply updates config + backup; rollback restores."""
        cfg.trade_manager.scalp.be_trigger_r = 1.0
        for i in range(22):
            self._insert_settled_trade(
                6000 + i, "XAUUSDm", "FVG_MITIGATION", "Asia",
                entry=3600.0, sl=3598.0, profit=-2.0, realized_r=-1.0,
                status="CLOSED_SL", mae=2.0, mfe=1.9
            )

        report = self.hq.run_nightly_audit(day_utc="2026-12-04", force=True)
        self.assertEqual(len(report["new_proposals"]), 1)
        prop = report["new_proposals"][0]
        self.assertEqual(prop["param_path"], "trade_manager.scalp.be_trigger_r")
        self.assertEqual(prop["proposed_value"], 0.9)

        applied = self.hq.apply_proposal(proposal_id=prop["id"])
        self.assertEqual(applied["status"], "applied")
        self.assertAlmostEqual(cfg.trade_manager.scalp.be_trigger_r, 0.9, places=2)
        self.assertTrue(os.path.exists(applied["backup_path"]))

        rb = self.hq.rollback_last_proposal()
        self.assertEqual(rb["status"], "rolled_back")
        self.assertAlmostEqual(cfg.trade_manager.scalp.be_trigger_r, 1.0, places=2)

    def test_auto_rollback_guard_on_20_bad_trades(self):
        """Applied proposal auto-rolls back if next 20 settled trades bleed."""
        cfg.trade_manager.scalp.be_trigger_r = 1.0
        for i in range(20):
            self._insert_settled_trade(
                7000 + i, "XAUUSDm", "FVG_MITIGATION", "Asia",
                entry=3600.0, sl=3598.0, profit=-2.0, realized_r=-1.0,
                status="CLOSED_SL", mae=2.0, mfe=1.9
            )
        report = self.hq.run_nightly_audit(day_utc="2026-12-04", force=True)
        pid = report["new_proposals"][0]["id"]
        self.hq.apply_proposal(proposal_id=pid)

        # Simulate 20 subsequent losing trades after apply
        for i in range(20):
            self._insert_settled_trade(
                8000 + i, "XAUUSDm", "FVG_MITIGATION", "Asia",
                entry=3600.0, sl=3598.0, profit=-2.0, realized_r=-1.0,
                status="CLOSED_SL", close_time="2026-12-05 10:00:00"
            )

        rb = self.hq.check_auto_rollback_guard()
        self.assertIsNotNone(rb)
        self.assertEqual(rb["status"], "rolled_back")

    def test_hq_fastapi_endpoints(self):
        """FastAPI /api/hq/status and /api/telemetry return valid HQ telemetry."""
        with patch("app.trading.exness_bridge.ExnessBridge.try_initialize_mt5", return_value=False), \
             patch("app.trading.exness_bridge.ExnessBridge.refresh_balance", return_value=None):
            import main
            resp = main.get_hq_status()
            self.assertEqual(resp.status_code, 200)
            payload = json.loads(resp.body.decode("utf-8"))
            self.assertIn("edge_matrix", payload)
            self.assertIn("active_quarantines", payload)
            self.assertIn("pending_proposals", payload)


if __name__ == "__main__":
    unittest.main()
