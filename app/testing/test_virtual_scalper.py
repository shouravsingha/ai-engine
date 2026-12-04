import unittest
from datetime import datetime, timezone
from app.config import cfg
from app.trading.trade_manager import TradeManager
from app.strategy.pre_trade_shield import PreTradeShield
from app.strategy.strategy_layer import StrategyLayer
import pandas as pd


class TestDynamicScalperV50(unittest.TestCase):
    def setUp(self):
        self._orig_use_virtual = cfg.scalp_engine.use_virtual_sl_tp
        self._orig_bypass = cfg.daily_limits.bypass_daily_limits
        self._orig_max_pos = cfg.daily_limits.max_open_positions
        self._orig_max_gold = cfg.daily_limits.max_open_gold_positions
        self._orig_max_crypto = cfg.daily_limits.max_open_crypto_positions
        self._orig_sym_cooldown = cfg.daily_limits.symbol_cooldown_minutes
        self._orig_consec_thresh = cfg.daily_limits.consecutive_loss_threshold
        self._orig_stop_consec = cfg.daily_limits.stop_day_after_consecutive
        self._orig_pause_mins = cfg.daily_limits.consecutive_loss_pause_minutes
        cfg.scalp_engine.use_virtual_sl_tp = True

    def tearDown(self):
        cfg.scalp_engine.use_virtual_sl_tp = self._orig_use_virtual
        cfg.daily_limits.bypass_daily_limits = self._orig_bypass
        cfg.daily_limits.max_open_positions = self._orig_max_pos
        cfg.daily_limits.max_open_gold_positions = self._orig_max_gold
        cfg.daily_limits.max_open_crypto_positions = self._orig_max_crypto
        cfg.daily_limits.symbol_cooldown_minutes = self._orig_sym_cooldown
        cfg.daily_limits.consecutive_loss_threshold = self._orig_consec_thresh
        cfg.daily_limits.stop_day_after_consecutive = self._orig_stop_consec
        cfg.daily_limits.consecutive_loss_pause_minutes = self._orig_pause_mins

    def test_bypass_daily_limits_in_shield(self):
        shield = PreTradeShield()
        shield.day_stopped = True
        shield.day_stop_reason = "3 consecutive losses test"
        cfg.daily_limits.bypass_daily_limits = True

        res = shield.evaluate_shield(
            current_equity=94.0,
            current_spread=0.25,
            open_positions=[],
            symbol="XAUUSDm",
            now_utc=datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
        )
        self.assertTrue(res["passed"], f"Expected shield to pass when bypass_daily_limits=True, got: {res}")

    def test_dynamic_profit_harvest_and_patient_hold(self):
        tm = TradeManager()
        df_candles = pd.DataFrame([
            {"close": 2700.0, "timestamp": 1000},
            {"close": 2700.2, "timestamp": 1010},
            {"close": 2700.5, "timestamp": 1020},
            {"close": 2701.0, "timestamp": 1030},
            {"close": 2701.8, "timestamp": 1060},
        ])

        # Trade 1: Favorable profit +$1.80 on 0.01 lot Gold -> Must trigger Dynamic Profit Harvest
        open_pos_profit = [{
            "ticket": 101,
            "side": "BUY",
            "symbol": "XAUUSDm",
            "open_price": 2700.0,
            "sl": 0.0,
            "tp": 0.0,
            "volume": 0.01,
            "profit": 1.80,
            "comment": "AI Engine SCALP M1_FAST_SCALP"
        }]

        actions_profit = tm.evaluate_candle_close(
            open_positions=open_pos_profit,
            df_candles=df_candles,
            current_spread=0.25,
            rolling_avg_spread=0.25,
            atr_14=1.5
        )
        self.assertEqual(len(actions_profit), 1)
        self.assertEqual(actions_profit[0]["action"], "close_position")
        self.assertIn("DYNAMIC PROFIT HARVEST", actions_profit[0]["reason"])

        # Trade 2: In small drawdown -$4.00 -> Must HOLD patiently (No action)
        open_pos_drawdown = [{
            "ticket": 102,
            "side": "BUY",
            "symbol": "XAUUSDm",
            "open_price": 2700.0,
            "sl": 0.0,
            "tp": 0.0,
            "volume": 0.01,
            "profit": -4.00,
            "comment": "AI Engine SCALP M1_FAST_SCALP"
        }]
        actions_drawdown = tm.evaluate_candle_close(
            open_positions=open_pos_drawdown,
            df_candles=df_candles,
            current_spread=0.25,
            rolling_avg_spread=0.25,
            atr_14=1.5
        )
        self.assertEqual(len(actions_drawdown), 0)

        # Trade 3: Severe loss exceeding catastrophic cap -$16.00 -> Must emergency close
        open_pos_catastrophic = [{
            "ticket": 103,
            "side": "BUY",
            "symbol": "XAUUSDm",
            "open_price": 2700.0,
            "sl": 0.0,
            "tp": 0.0,
            "volume": 0.01,
            "profit": -16.50,
            "comment": "AI Engine SCALP M1_FAST_SCALP"
        }]
        actions_catastrophic = tm.evaluate_candle_close(
            open_positions=open_pos_catastrophic,
            df_candles=df_candles,
            current_spread=0.25,
            rolling_avg_spread=0.25,
            atr_14=1.5
        )
        self.assertEqual(len(actions_catastrophic), 1)
        self.assertIn("CATASTROPHIC STOP CUT", actions_catastrophic[0]["reason"])

    def test_m1_fast_scalp_setup_detection(self):
        strat = StrategyLayer()
        rows = []
        # Build 30 rising M1 candles (EMA9 > EMA21)
        price = 2700.0
        for i in range(30):
            price += 0.20
            rows.append({
                "open": price - 0.10,
                "high": price + 0.15,
                "low": price - 0.12,
                "close": price,
                "tick_volume": 100
            })
        df_m1 = pd.DataFrame(rows)
        setup = strat.check_m1_fast_scalp(df_m1, atr_14=1.2)
        self.assertIsNotNone(setup)
        self.assertEqual(setup["setup_type"], "M1_FAST_SCALP")
        self.assertEqual(setup["bias"], "BUY")


    def test_realtime_virtual_scalp_harvester_gold_and_crypto(self):
        tm = TradeManager()
        # 1. Gold trade in profit +$1.80 -> Banks profit immediately
        # 2. BTC trade in profit +$0.35 -> Banks profit immediately (crypto threshold)
        # 3. Gold in small drawdown -$3.50 -> Holds patiently
        # 4. BTC in catastrophic drawdown -$16.00 -> Emergency cut
        positions = [
            {"ticket": 201, "symbol": "XAUUSDm", "side": "BUY", "volume": 0.01, "open_price": 2700.0, "current_price": 2701.8, "sl": 0.0, "tp": 0.0, "profit": 1.80, "comment": "M1_FAST_SCALP"},
            {"ticket": 202, "symbol": "BTCUSDm", "side": "BUY", "volume": 0.01, "open_price": 60500.0, "current_price": 60535.0, "sl": 0.0, "tp": 0.0, "profit": 0.35, "comment": "M1_FAST_SCALP"},
            {"ticket": 203, "symbol": "XAUUSDm", "side": "BUY", "volume": 0.01, "open_price": 2700.0, "current_price": 2696.5, "sl": 0.0, "tp": 0.0, "profit": -3.50, "comment": "M1_FAST_SCALP"},
            {"ticket": 204, "symbol": "BTCUSDm", "side": "BUY", "volume": 0.01, "open_price": 60500.0, "current_price": 58900.0, "sl": 0.0, "tp": 0.0, "profit": -16.00, "comment": "M1_FAST_SCALP"},
        ]

        actions = tm.evaluate_realtime_virtual_scalp(positions)
        action_tickets = {a["ticket"]: a for a in actions}

        self.assertIn(201, action_tickets)
        self.assertIn("DYNAMIC PROFIT HARVEST", action_tickets[201]["reason"])

        self.assertIn(202, action_tickets)
        self.assertIn("DYNAMIC PROFIT HARVEST", action_tickets[202]["reason"])

        self.assertNotIn(203, action_tickets)  # Patient hold!

        self.assertIn(204, action_tickets)
        self.assertIn("CATASTROPHIC STOP CUT", action_tickets[204]["reason"])

    def test_shield_dedicated_gold_slots_when_crypto_filled(self):
        shield = PreTradeShield()
        cfg.daily_limits.bypass_daily_limits = True
        cfg.daily_limits.max_open_positions = 7
        cfg.daily_limits.max_open_gold_positions = 4
        cfg.daily_limits.max_open_crypto_positions = 2

        # 2 BTC positions already open
        existing_crypto = [
            {"ticket": 301, "symbol": "BTCUSDm", "volume": 0.01},
            {"ticket": 302, "symbol": "BTCUSDm", "volume": 0.01},
        ]

        # 3rd BTC trade should be rejected by symbol cap
        btc_res = shield.evaluate_shield(
            current_equity=95.0,
            current_spread=20.0,
            open_positions=existing_crypto,
            symbol="BTCUSDm"
        )
        self.assertFalse(btc_res["passed"])
        self.assertEqual(btc_res["veto_code"], "MAX_SYMBOL_POSITIONS")

        # But Gold trade should be APPROVED!
        gold_res = shield.evaluate_shield(
            current_equity=95.0,
            current_spread=0.25,
            open_positions=existing_crypto,
            symbol="XAUUSDm",
            now_utc=datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
        )
        self.assertTrue(gold_res["passed"], f"Expected Gold to pass, got: {gold_res}")

    def test_virtual_sl_hit_closes_registered_trade(self):
        tm = TradeManager()
        tm.register_trade(ticket=401, style="scalp", entry_price=3650.0, sl=3647.0, tp=3655.0, side="BUY", volume=0.01)
        # Price drops to 3646.9 (below virtual SL 3647.0), profit -$3.10 (above catastrophic cap -$4.50)
        actions = tm.evaluate_realtime_virtual_scalp([{
            "ticket": 401,
            "symbol": "XAUUSDm",
            "side": "BUY",
            "volume": 0.01,
            "open_price": 3650.0,
            "current_price": 3646.9,
            "sl": 0.0,
            "tp": 0.0,
            "profit": -3.10,
            "comment": "M1_FAST_SCALP"
        }])
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action"], "close_position")
        self.assertIn("VIRTUAL SL HIT", actions[0]["reason"])

    def test_same_symbol_opposite_hedge_vetoed(self):
        from app.strategy.rules_engine import RulesEngine
        rules = RulesEngine()
        open_pos = [{"ticket": 501, "symbol": "XAUUSDm", "side": "SELL", "volume": 0.01}]
        proposal = {
            "bias": "BUY",
            "entry": 3642.0,
            "sl": 3639.0,
            "tp": 3647.0,
            "confluences": ["A", "B", "C"],
            "setup_type": "TREND_PULLBACK"
        }
        res = rules.validate_proposal(
            proposal=proposal,
            style="scalp",
            htf_bias="BULLISH",
            current_price=3642.0,
            current_spread=0.20,
            atr_14=2.0,
            symbol="XAUUSDm",
            open_positions=open_pos
        )
        self.assertFalse(res["approved"])
        self.assertIn("SAME_SYMBOL_HEDGE VETO", res["reason"])

    def test_symbol_cooldown_and_streak_pause_when_bypassed(self):
        shield = PreTradeShield()
        cfg.daily_limits.bypass_daily_limits = True
        cfg.daily_limits.symbol_cooldown_minutes = 15
        cfg.daily_limits.consecutive_loss_threshold = 2
        cfg.daily_limits.stop_day_after_consecutive = 2
        cfg.daily_limits.consecutive_loss_pause_minutes = 30

        now_dt = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        t0 = now_dt.timestamp()
        shield.update_daily_state(70.0, now_utc=now_dt)
        shield.record_trade_settlement(pnl=-2.50, now_ts=t0, symbol="XAUUSDm")

        # 5 minutes later: same symbol XAUUSDm should hit SYMBOL_COOLDOWN
        res_gold = shield.evaluate_shield(
            current_equity=70.0,
            current_spread=0.20,
            open_positions=[],
            symbol="XAUUSDm",
            now_utc=datetime(2026, 12, 2, 10, 5, tzinfo=timezone.utc)
        )
        self.assertFalse(res_gold["passed"])
        self.assertEqual(res_gold["veto_code"], "SYMBOL_COOLDOWN")

        # Record 2nd consecutive loss -> must set pause_until_timestamp even when >= stop_day_after_consecutive
        shield.record_trade_settlement(pnl=-2.00, now_ts=t0 + 60, symbol="BTCUSDm")
        res_btc = shield.evaluate_shield(
            current_equity=68.0,
            current_spread=20.0,
            open_positions=[],
            symbol="BTCUSDm",
            now_utc=datetime(2026, 12, 2, 10, 5, tzinfo=timezone.utc)
        )
        self.assertFalse(res_btc["passed"])
        self.assertEqual(res_btc["veto_code"], "STREAK_PAUSE")


if __name__ == "__main__":
    unittest.main()
