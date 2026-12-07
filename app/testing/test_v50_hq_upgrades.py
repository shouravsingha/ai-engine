import unittest
from datetime import datetime, timezone, time as dt_time
import pandas as pd
from unittest.mock import MagicMock, patch

from app.config import cfg
from app.strategy.strategy_layer import StrategyLayer
from app.strategy.pre_trade_shield import PreTradeShield
from app.strategy.rules_engine import RulesEngine
from app.trading.trade_manager import TradeManager
from app.trading.exness_bridge import ExnessBridge


class TestV50HQUpgrades(unittest.TestCase):

    def setUp(self):
        self.strategy = StrategyLayer()
        self.shield = PreTradeShield()
        self.rules = RulesEngine()
        self.tm = TradeManager()

    def test_m1_scalp_smart_cooldown(self):
        """Tests that M1 Fast Scalp enforces cooldown between consecutive entries."""
        prev_cooldown = cfg.scalp_engine.m1_cooldown_bars
        cfg.scalp_engine.m1_cooldown_bars = 3
        try:
            # Generate dummy M1 candles
            candles = []
            base_p = 2700.0
            for i in range(30):
                candles.append({
                    "open": base_p + (i * 0.1),
                    "high": base_p + (i * 0.1) + 0.3,
                    "low": base_p + (i * 0.1) - 0.1,
                    "close": base_p + (i * 0.1) + 0.2,
                    "volume": 100,
                    "tick_volume": 100,
                    "time": 1000 + (i * 60)
                })
            df_m1 = pd.DataFrame(candles)

            # First trigger should be evaluated
            cand = self.strategy.check_m1_fast_scalp(df_m1, atr_14=1.5, current_price=2703.2, symbol="XAUUSDm")
            self.assertIsNotNone(cand, "Expected initial M1 scalp candidate to trigger.")
            latest_ts = int(df_m1.iloc[-1]["time"])
            self.strategy.record_m1_scalp_entry("XAUUSDm", latest_ts)

            # Immediate next check on same timestamp or within 2 minutes must be blocked by cooldown
            cand_blocked = self.strategy.check_m1_fast_scalp(df_m1, atr_14=1.5, current_price=2703.2, symbol="XAUUSDm")
            self.assertIsNone(cand_blocked, "Expected M1 scalp to be blocked during cooldown period.")

            # Advancing timestamp past cooldown (3 bars * 60 = 180s)
            df_m1_future = df_m1.copy()
            df_m1_future.iloc[-1, df_m1_future.columns.get_loc("time")] = latest_ts + 240
            cand_allowed = self.strategy.check_m1_fast_scalp(df_m1_future, atr_14=1.5, current_price=2703.2, symbol="XAUUSDm")
            self.assertIsNotNone(cand_allowed, "Expected M1 scalp to be allowed after cooldown expires.")
        finally:
            cfg.scalp_engine.m1_cooldown_bars = prev_cooldown

    def test_correlation_shield_portfolio_exposure(self):
        """Tests that correlation shield blocks adding a 3rd SELL when 2 SELLs already exist."""
        prev_corr = cfg.daily_limits.correlation_shield_enabled
        prev_same_dir = cfg.daily_limits.max_same_direction_portfolio
        prev_max_pos = cfg.daily_limits.max_open_positions
        cfg.daily_limits.correlation_shield_enabled = True
        cfg.daily_limits.max_same_direction_portfolio = 2
        cfg.daily_limits.max_open_positions = 4
        try:
            open_positions = [
                {"ticket": 101, "symbol": "BTCUSDm", "side": "SELL", "type": 1},
                {"ticket": 102, "symbol": "ETHUSDm", "side": "SELL", "type": 1},
            ]

            # 1. PreTradeShield evaluation with proposed_bias="SELL"
            res_sell = self.shield.evaluate_shield(
                current_equity=150.0,
                current_spread=0.25,
                open_positions=open_positions,
                symbol="XAUUSDm",
                proposed_bias="SELL",
                now_utc=datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
            )
            self.assertFalse(res_sell["passed"], "Expected PreTradeShield to veto 3rd SELL.")
            self.assertEqual(res_sell["veto_code"], "CORRELATION_LIMIT")

            # 2. PreTradeShield evaluation with proposed_bias="BUY" (Opposite direction must pass)
            res_buy = self.shield.evaluate_shield(
                current_equity=150.0,
                current_spread=0.25,
                open_positions=open_positions,
                symbol="XAUUSDm",
                proposed_bias="BUY",
                now_utc=datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
            )
            self.assertTrue(res_buy["passed"], "Expected PreTradeShield to approve BUY (hedging portfolio).")

            # 3. RulesEngine verification
            proposal_sell = {
                "bias": "SELL",
                "entry": 2700.0,
                "sl": 2705.0,
                "tp": 2690.0,
                "confluences": ["EMA Alignment", "VWAP Hold", "Order Flow Absorption"],
                "setup_type": "TREND_PULLBACK"
            }
            val_sell = self.rules.validate_proposal(
                proposal=proposal_sell,
                style="scalp",
                htf_bias="BEARISH",
                current_price=2700.0,
                current_spread=0.25,
                atr_14=2.0,
                symbol="XAUUSDm",
                open_positions=open_positions
            )
            self.assertFalse(val_sell["approved"], "Expected RulesEngine to VETO 3rd SELL.")
            self.assertIn("CORRELATION VETO", val_sell["reason"])
        finally:
            cfg.daily_limits.correlation_shield_enabled = prev_corr
            cfg.daily_limits.max_same_direction_portfolio = prev_same_dir
            cfg.daily_limits.max_open_positions = prev_max_pos

    def test_friday_metals_auto_flatten(self):
        """Tests that open Gold positions are automatically flattened before Friday weekend close."""
        prev_flatten = cfg.sessions.auto_flatten_friday_metals
        prev_flatten_time = cfg.sessions.friday_flatten_time_utc
        cfg.sessions.auto_flatten_friday_metals = True
        cfg.sessions.friday_flatten_time_utc = dt_time(21, 30)
        try:
            # Friday 21:35 UTC (after 21:30 cutoff)
            friday_night = datetime(2026, 11, 27, 21, 35, tzinfo=timezone.utc)

            df_candles = pd.DataFrame([
                {"close": 2700.0, "timestamp": 1000},
                {"close": 2700.2, "timestamp": 1010},
                {"close": 2700.5, "timestamp": 1020},
                {"close": 2701.0, "timestamp": 1030},
                {"close": 2701.8, "timestamp": 1060},
            ])

            open_gold = [{
                "ticket": 501,
                "side": "BUY",
                "symbol": "XAUUSDm",
                "open_price": 2700.0,
                "sl": 0.0,
                "tp": 0.0,
                "volume": 0.01,
                "profit": 0.50,
                "comment": "AI Engine SCALP"
            }]

            actions_gold = self.tm.evaluate_candle_close(
                open_positions=open_gold,
                df_candles=df_candles,
                current_spread=0.25,
                rolling_avg_spread=0.25,
                atr_14=1.5,
                now_utc=friday_night
            )
            self.assertTrue(len(actions_gold) > 0, "Expected Friday auto-flatten action for Gold.")
            self.assertEqual(actions_gold[0]["action"], "close_position")
            self.assertIn("FRIDAY_AUTO_FLATTEN", actions_gold[0]["reason"])

            # Crypto (BTCUSDm) on Friday night must NOT be auto-flattened (24/7 trading)
            open_crypto = [{
                "ticket": 502,
                "side": "BUY",
                "symbol": "BTCUSDm",
                "open_price": 60000.0,
                "sl": 0.0,
                "tp": 0.0,
                "volume": 0.01,
                "profit": 0.10,
                "comment": "AI Engine SCALP"
            }]
            actions_crypto = self.tm.evaluate_candle_close(
                open_positions=open_crypto,
                df_candles=df_candles,
                current_spread=20.0,
                rolling_avg_spread=20.0,
                atr_14=200.0,
                now_utc=friday_night
            )
            self.assertEqual(len(actions_crypto), 0, "Expected Crypto to remain open over Friday night (24/7).")
        finally:
            cfg.sessions.auto_flatten_friday_metals = prev_flatten
            cfg.sessions.friday_flatten_time_utc = prev_flatten_time

    def test_limit_order_execution_and_cancel_stale(self):
        """Tests pending limit order parameter support and stale order cleanup method."""
        with patch("app.trading.exness_bridge.ExnessBridge.try_initialize_mt5", return_value=False), \
             patch("app.trading.exness_bridge.ExnessBridge.refresh_balance", return_value=None):
            bridge = ExnessBridge()
            self.assertTrue(hasattr(bridge, "execute_live_order"))
            self.assertTrue(hasattr(bridge, "cancel_stale_pending_orders"))

            # When offline or tunnel mode, execute_live_order queues command
            res = bridge.execute_live_order(
                symbol="XAUUSDm",
                side="BUY",
                volume=0.01,
                sl=2690.0,
                tp=2720.0,
                is_limit_order=True,
                limit_price=2695.0
            )
            self.assertEqual(res.get("status"), "queued")
            self.assertEqual(bridge.cancel_stale_pending_orders(), 0)

    def test_mt5_auto_reconnect_on_disconnect(self):
        """Tests that ExnessBridge attempts mt5 shutdown + re-init when account_info returns None."""
        with patch("app.trading.exness_bridge.ExnessBridge.try_initialize_mt5", return_value=False) as mock_init, \
             patch("app.trading.exness_bridge.mt5") as mock_mt5:
            bridge = ExnessBridge()
            bridge.connected = True
            bridge.live_terminal = True
            mock_init.reset_mock()
            mock_init.return_value = True
            mock_mt5.account_info.return_value = None

            bridge.refresh_balance()

            mock_mt5.shutdown.assert_called_once()
            mock_init.assert_called_once()


if __name__ == "__main__":
    unittest.main()
