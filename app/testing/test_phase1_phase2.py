import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock
import pandas as pd
import numpy as np

from app.strategy.pre_trade_shield import PreTradeShield
from app.strategy.strategy_layer import StrategyLayer
from app.core.orchestrator import MasterOrchestrator


class TestPhase1AndPhase2Fixes(unittest.TestCase):
    def test_per_symbol_spread_isolation(self):
        shield = PreTradeShield()
        shield.add_spread_sample(25.0, symbol="BTCUSDm")
        shield.add_spread_sample(0.22, symbol="XAUUSDm")
        self.assertAlmostEqual(shield.get_rolling_avg_spread("BTCUSDm"), 25.0, places=2)
        self.assertAlmostEqual(shield.get_rolling_avg_spread("XAUUSDm"), 0.22, places=2)

    def test_shield_respects_max_open_positions(self):
        from app.config import cfg
        orig_max_pos = cfg.daily_limits.max_open_positions
        orig_max_crypto = cfg.daily_limits.max_open_crypto_positions
        cfg.daily_limits.max_open_positions = 3
        cfg.daily_limits.max_open_crypto_positions = 2
        try:
            shield = PreTradeShield()
            now = datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)
            open_pos = [{"ticket": 1, "symbol": "BTCUSDm", "timeframe": "M15"}]
            # Different symbol should be allowed when max_open_positions=3
            res_diff = shield.evaluate_shield(
                current_equity=1000.0,
                current_spread=2.0,
                open_positions=open_pos,
                symbol="ETHUSDm",
                proposed_trade_style="scalp",
                now_utc=now,
            )
            self.assertTrue(res_diff["passed"], f"Expected shield to allow 2nd position on different symbol, got: {res_diff}")

            # Third position on same crypto symbol exceeds max_open_crypto_positions (2)
            open_pos_two = [
                {"ticket": 1, "symbol": "BTCUSDm", "timeframe": "M15"},
                {"ticket": 2, "symbol": "BTCUSDm", "timeframe": "M5"},
            ]
            res_same = shield.evaluate_shield(
                current_equity=1000.0,
                current_spread=20.0,
                open_positions=open_pos_two,
                symbol="BTCUSDm",
                proposed_trade_style="scalp",
                now_utc=now,
            )
            self.assertFalse(res_same["passed"])
            self.assertEqual(res_same["veto_code"], "MAX_SYMBOL_POSITIONS")
        finally:
            cfg.daily_limits.max_open_positions = orig_max_pos
            cfg.daily_limits.max_open_crypto_positions = orig_max_crypto

    def test_session_orb_sweep_and_regime_ranking(self):
        strat = StrategyLayer()
        # Build 15 bars consolidating 2700-2703, then bar 16 breaks out strongly to 2708
        rows = []
        for i in range(15):
            rows.append({"open": 2701.0, "high": 2703.0, "low": 2700.0, "close": 2702.0, "tick_volume": 100})
        rows.append({"open": 2702.0, "high": 2708.5, "low": 2701.8, "close": 2708.0, "tick_volume": 300})
        df = pd.DataFrame(rows)
        orb = strat.check_session_orb_sweep(df, htf_bias="BULLISH", atr_14=2.0)
        self.assertIsNotNone(orb)
        self.assertEqual(orb["bias"], "BUY")
        self.assertEqual(orb["setup_type"], "BREAKOUT_RETEST")

        cands = [
            {"setup_type": "BREAKOUT_RETEST"},
            {"setup_type": "LIQUIDITY_SWEEP"},
        ]
        ranked = strat.rank_candidates_by_session(cands, session="NY_OVERLAP", symbol="XAUUSDm", regime="RANGE")
        self.assertEqual(ranked[0]["setup_type"], "LIQUIDITY_SWEEP")

    def test_sync_closed_trades_updates_db_and_shield(self):
        orch = MasterOrchestrator.__new__(MasterOrchestrator)
        orch.symbol = "BTCUSDm"
        orch.system_logs = []
        orch.exness = MagicMock()
        orch.exness.connected = True
        orch.exness.live_terminal = True
        orch.exness.equity = 1050.0
        orch.exness.balance = 1050.0
        orch.exness.get_closed_position_deals.return_value = {
            999: {
                "ticket": 999,
                "symbol": "BTCUSDm",
                "close_price": 91000.0,
                "profit": 50.0,
                "status": "CLOSED_TP",
                "close_reason": "Take Profit hit",
            }
        }
        orch.trade_manager = MagicMock()
        orch.trade_manager.managed_trades = {
            999: {"entry_price": 90000.0, "side": "BUY", "risk_dist": 500.0, "highest_favorable_price": 91000.0}
        }
        orch.db = MagicMock()
        orch.shield = MagicMock()
        orch.telegram = MagicMock()

        orch.sync_closed_trades(open_positions=[])
        orch.db.record_trade_close.assert_called_once()
        orch.shield.record_trade_settlement.assert_called_once_with(pnl=50.0, symbol="BTCUSDm")
        orch.telegram.send_exit_alert.assert_called_once()
        self.assertNotIn(999, orch.trade_manager.managed_trades)

    def test_gemini_api_failure_recognizes_429_and_timeouts(self):
        self.assertTrue(MasterOrchestrator._is_gemini_api_failure("Gemini API returned status 429: quota exceeded"))
        self.assertTrue(MasterOrchestrator._is_gemini_api_failure("Gemini API returned status 503: high demand"))
        self.assertTrue(MasterOrchestrator._is_gemini_api_failure("Gemini API exception: Read timed out."))
        self.assertTrue(MasterOrchestrator._is_gemini_api_failure("Gemini API returned status 404."))
        # Genuine AI veto should NOT be treated as an API failure
        self.assertFalse(MasterOrchestrator._is_gemini_api_failure("Market structure bearish, hold SL."))

    def test_pre_check_skips_gemini_when_sizer_vetoes(self):
        from app.strategy.rules_engine import RulesEngine
        from app.trading.position_sizer import PositionSizer
        from app.config import cfg

        orch = MasterOrchestrator.__new__(MasterOrchestrator)
        orch.is_paused = False
        orch.symbol = "XAUUSDm"
        orch.system_logs = []
        orch._mt5_disconnect_alerted = False
        orch._last_m5_ts = {}
        orch._last_m15_ts_map = {}
        orch._last_daily_report_day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        orch._pending_limit_tickets = {}
        orch._veto_log_cache = {}
        orch._gemini_eval_cache = {}

        orch.exness = MagicMock()
        orch.exness.connected = True
        orch.exness.live_terminal = False
        orch.exness.equity = 100.0
        orch.exness.balance = 100.0
        orch.exness.open_positions = []
        orch.exness.get_pending_orders.return_value = []

        orch.risk_manager = MagicMock()
        orch.risk_manager.evaluate_kill_switch.return_value = {"kill_switch": False}
        orch.trade_manager = MagicMock()
        orch.trade_manager.managed_trades = {}
        orch.shield = MagicMock()
        orch.shield.is_gold_active.return_value = True
        orch.shield.is_crypto_symbol.return_value = False
        orch.shield.evaluate_shield.return_value = {"passed": True, "session": "London"}
        orch.shield.get_rolling_avg_spread.return_value = 0.20

        orch.regime = MagicMock()
        orch.regime.classify_regime.return_value = {"regime": "RANGE", "trend_direction": "BULLISH"}
        orch.evolver = MagicMock()
        orch.evolver.is_setup_quarantined.return_value = False
        orch.telegram = MagicMock()
        orch.db = MagicMock()
        orch.rules = RulesEngine()
        orch.sizer = PositionSizer()
        orch.gemini = MagicMock()
        orch.gemini.is_configured.return_value = True

        # Wide $12 SL candidate on Gold -> fails $4.80 micro_min_lot_max_risk_usd SIZING VETO
        wide_cand = {
            "setup_type": "FVG_MITIGATION",
            "bias": "BUY",
            "entry": 3660.0,
            "sl": 3648.0,
            "tp": 3684.0,
            "style": "scalp",
            "confluences": ["HTF Bullish Bias", "Bullish FVG Mitigated", "OrderFlow: Rising CVD momentum"]
        }
        orch.strategy = MagicMock()
        orch.strategy.evaluate_htf_bias.return_value = {"bias": "BULLISH"}
        orch.strategy.scan_opportunities.return_value = [dict(wide_cand)]
        orch.strategy.rank_candidates_by_session.side_effect = lambda cands, **kw: cands

        df_m5 = pd.DataFrame([
            {"time": 1000 + i * 300, "open": 3658.0, "high": 3662.0, "low": 3656.0, "close": 3660.0, "tick_volume": 100}
            for i in range(25)
        ])
        orch.fetch_rates = MagicMock(side_effect=lambda tf, count=100, symbol=None: df_m5 if tf in ("M5", "M15", "H1", "M1") else pd.DataFrame())

        orig_cf = cfg.crypto_fallback.enabled
        cfg.crypto_fallback.enabled = False
        try:
            orch.run_cycle()
            orch.run_cycle()
        finally:
            cfg.crypto_fallback.enabled = orig_cf

        # Gemini must NEVER be called for a sizing-vetoed candidate
        orch.gemini.generate_proposal.assert_not_called()
        sizing_logs = [l for l in orch.system_logs if "SIZING VETO" in l]
        self.assertEqual(len(sizing_logs), 1, "Expected SIZING VETO to log once per candle.")


if __name__ == "__main__":
    unittest.main()
