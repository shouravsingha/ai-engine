"""
Unit tests for Pre-Trade Shield & Regime Detector
Validates all deterministic gating logic.
"""

import unittest
from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np

from app.strategy.pre_trade_shield import PreTradeShield
from app.strategy.regime_detector import RegimeDetector
from app.data.news_calendar import NewsCalendar
from app.config import cfg


class TestPreTradeShield(unittest.TestCase):
    def setUp(self):
        self._orig_bypass = cfg.daily_limits.bypass_daily_limits
        self._orig_consec_thresh = cfg.daily_limits.consecutive_loss_threshold
        self._orig_stop_consec = cfg.daily_limits.stop_day_after_consecutive
        self._orig_pause_mins = cfg.daily_limits.consecutive_loss_pause_minutes

        cfg.daily_limits.bypass_daily_limits = False
        cfg.daily_limits.consecutive_loss_threshold = 2
        cfg.daily_limits.stop_day_after_consecutive = 3
        cfg.daily_limits.consecutive_loss_pause_minutes = 60

        self.news_cal = NewsCalendar()
        self.news_cal.events = []  # clear events for clean testing
        self.shield = PreTradeShield(news_calendar=self.news_cal)

    def tearDown(self):
        cfg.daily_limits.bypass_daily_limits = self._orig_bypass
        cfg.daily_limits.consecutive_loss_threshold = self._orig_consec_thresh
        cfg.daily_limits.stop_day_after_consecutive = self._orig_stop_consec
        cfg.daily_limits.consecutive_loss_pause_minutes = self._orig_pause_mins

    def test_allowed_session_london(self):
        # 09:30 UTC Tuesday -> London session allowed
        dt = datetime(2026, 11, 24, 9, 30, tzinfo=timezone.utc)
        res = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt
        )
        self.assertTrue(res["passed"], f"Expected pass, got: {res}")
        self.assertEqual(res["session"], "London")

    def test_outside_session_blocked(self):
        # 22:30 UTC Tuesday -> After rollover, outside allowed windows
        dt = datetime(2026, 11, 24, 22, 30, tzinfo=timezone.utc)
        res = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["veto_code"], "OUTSIDE_SESSION")

    def test_spread_absolute_limit(self):
        # 09:30 UTC, spread 0.50 > max_absolute 0.45
        dt = datetime(2026, 11, 24, 9, 30, tzinfo=timezone.utc)
        res = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=0.50,
            open_positions=[],
            now_utc=dt
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["veto_code"], "SPREAD_ABSOLUTE")

    def test_friday_last_hour_blocked(self):
        # Friday 20:30 UTC
        dt = datetime(2026, 11, 27, 20, 30, tzinfo=timezone.utc)
        res = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["veto_code"], "FRIDAY_CLOSE")

    def test_rollover_window_blocked(self):
        # Tuesday 22:00 UTC (between 21:45 and 22:15)
        dt = datetime(2026, 11, 24, 22, 0, tzinfo=timezone.utc)
        res = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["veto_code"], "ROLLOVER")

    def test_daily_loss_cap(self):
        dt = datetime(2026, 11, 24, 9, 30, tzinfo=timezone.utc)
        self.shield.update_daily_state(current_equity=100.0, now_utc=dt)
        # Suffer $2.50 loss on $100 equity (2.5% > 2.0% cap)
        self.shield.record_trade_settlement(pnl=-2.50)

        res = self.shield.evaluate_shield(
            current_equity=97.50,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt
        )
        self.assertFalse(res["passed"])
        self.assertIn(res["veto_code"], ["DAILY_LOSS_CAP", "DAY_STOP"])

    def test_consecutive_loss_pause(self):
        dt = datetime(2026, 11, 24, 9, 30, tzinfo=timezone.utc)
        self.shield.update_daily_state(current_equity=100.0, now_utc=dt)
        # 2 losses of $0.50 (1% total loss, below 2% cap)
        self.shield.record_trade_settlement(pnl=-0.50, now_ts=dt.timestamp())
        self.shield.record_trade_settlement(pnl=-0.50, now_ts=dt.timestamp())

        # Attempt next trade 5 minutes later -> should be paused for 60 min
        dt_next = dt + timedelta(minutes=5)
        res = self.shield.evaluate_shield(
            current_equity=99.0,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt_next
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["veto_code"], "STREAK_PAUSE")

    def test_three_consecutive_losses_stops_day(self):
        dt = datetime(2026, 11, 24, 9, 30, tzinfo=timezone.utc)
        self.shield.update_daily_state(current_equity=100.0, now_utc=dt)
        self.shield.record_trade_settlement(pnl=-0.30)
        self.shield.record_trade_settlement(pnl=-0.30)
        self.shield.record_trade_settlement(pnl=-0.30)  # 3rd consecutive loss

        # Even after 2 hours, entire day is halted
        dt_later = dt + timedelta(hours=2)
        res = self.shield.evaluate_shield(
            current_equity=99.10,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt_later
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["veto_code"], "DAY_STOP")

    def test_news_blackout(self):
        # Event at 14:00 UTC
        evt = datetime(2026, 11, 24, 14, 0, tzinfo=timezone.utc)
        self.news_cal.add_event(evt)

        # 13:40 UTC is 20 min before (inside 30m window)
        dt = datetime(2026, 11, 24, 13, 40, tzinfo=timezone.utc)
        res = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=0.25,
            open_positions=[],
            now_utc=dt
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["veto_code"], "NEWS_BLACKOUT")

    def test_gold_active_status(self):
        # London session Tuesday -> True
        dt_london = datetime(2026, 11, 24, 9, 30, tzinfo=timezone.utc)
        self.assertTrue(self.shield.is_gold_active(now_utc=dt_london))

        # Weekend Saturday -> False
        dt_sat = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(self.shield.is_gold_active(now_utc=dt_sat))

        # Off-hours after rollover (22:30 UTC Tuesday) -> False
        dt_off = datetime(2026, 11, 24, 22, 30, tzinfo=timezone.utc)
        self.assertFalse(self.shield.is_gold_active(now_utc=dt_off))

    def test_crypto_fallback_on_weekend_and_off_hours(self):
        # Saturday at 14:00 UTC
        dt_sat = datetime(2026, 11, 28, 14, 0, tzinfo=timezone.utc)

        # Gold should be blocked
        res_gold = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=0.25,
            open_positions=[],
            symbol="XAUUSDm",
            now_utc=dt_sat
        )
        self.assertFalse(res_gold["passed"])
        self.assertEqual(res_gold["veto_code"], "WEEKEND")

        # BTCUSDm should pass 24/7 on weekend
        res_btc = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=20.0,  # Below 35.0 limit
            open_positions=[],
            symbol="BTCUSDm",
            now_utc=dt_sat
        )
        self.assertTrue(res_btc["passed"], f"BTC should pass 24/7, got: {res_btc}")
        self.assertEqual(res_btc["session"], "CRYPTO_24_7")

    def test_crypto_spread_limits(self):
        dt_sat = datetime(2026, 11, 28, 14, 0, tzinfo=timezone.utc)
        # BTC spread 40.0 > 35.0 max ceiling
        res_btc_wide = self.shield.evaluate_shield(
            current_equity=100.0,
            current_spread=40.0,
            open_positions=[],
            symbol="BTCUSDm",
            now_utc=dt_sat
        )
        self.assertFalse(res_btc_wide["passed"])
        self.assertEqual(res_btc_wide["veto_code"], "SPREAD_ABSOLUTE")


class TestRegimeDetector(unittest.TestCase):
    def setUp(self):
        self.detector = RegimeDetector()

    def _make_df(self, n=50, trend_direction=1.0, noise=0.2):
        prices = []
        curr = 2700.0
        for i in range(n):
            curr += (trend_direction * 0.8) + np.random.normal(0, noise)
            high = curr + abs(np.random.normal(0.5, 0.2))
            low = curr - abs(np.random.normal(0.5, 0.2))
            close = curr
            open_p = curr - (trend_direction * 0.4)
            prices.append({
                "open": open_p, "high": high, "low": low, "close": close, "tick_volume": 100
            })
        return pd.DataFrame(prices)

    def test_regime_classification_structure(self):
        df = self._make_df(n=50, trend_direction=1.5)
        regime = self.detector.classify_regime(df)
        self.assertIn("regime", regime)
        self.assertIn("adx_14", regime)
        self.assertIn("atr_14", regime)
        self.assertIn(regime["regime"], ["TREND", "RANGE", "SKIP", "CHOP"])


if __name__ == "__main__":
    unittest.main()
