import json
import unittest
from unittest.mock import patch, MagicMock

from app.trading.position_sizer import PositionSizer
from app.strategy.strategy_layer import StrategyLayer
from app.data.news_calendar import NewsCalendar


class TestV40Upgrades(unittest.TestCase):
    def test_micro_account_btc_001_lot_allowed(self):
        sizer = PositionSizer()
        res = sizer.calculate_lots(
            account_equity=99.0,
            entry=60000.0,
            sl=59680.0,  # $320 SL -> $3.20 risk on 0.01 lot (< $3.50 micro cap)
            style="scalp",
            symbol="BTCUSDm",
            contract_size=1.0,
        )
        self.assertTrue(res["approved"], f"Expected micro BTC 0.01 lot to be approved, got: {res}")
        self.assertEqual(res["lots"], 0.01)

    def test_align_tp_to_liquidity_snaps_within_r_band(self):
        strat = StrategyLayer()
        mtf_ctx = {
            "h1_trend_fvg": {"recent_swing_high": 2718.0},
            "d1_bias": {"pdh": 2730.0},
        }
        # Entry 2700, SL 2690 (risk=10), default TP 2720 (2R); H1 swing high at 2718 (1.8R) should snap TP to ~2717.5
        snapped = strat.align_tp_to_liquidity(
            entry=2700.0, sl=2690.0, tp=2720.0, side="BUY", mtf_context=mtf_ctx
        )
        self.assertLess(snapped, 2718.0)
        self.assertGreater(snapped, 2715.0)

    def test_news_calendar_forexfactory_parse_and_offline_fallback(self):
        cal = NewsCalendar()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = [
            {"country": "USD", "impact": "High", "date": "2026-11-27T13:30:00-05:00"},
            {"country": "EUR", "impact": "Low", "date": "2026-11-27T10:00:00-05:00"},
        ]
        with patch("app.data.news_calendar.requests.get", return_value=mock_resp):
            added = cal.fetch_forexfactory_events()
        self.assertEqual(added, 1)

        with patch("app.data.news_calendar.requests.get", side_effect=Exception("Offline")):
            added_offline = cal.fetch_forexfactory_events()
        self.assertEqual(added_offline, 0)

    def test_fastapi_warroom_endpoints(self):
        with patch("app.trading.exness_bridge.ExnessBridge.try_initialize_mt5", return_value=False), \
             patch("app.trading.exness_bridge.ExnessBridge.refresh_balance", return_value=None):
            import main
            resp_tel = main.get_telemetry()
            self.assertEqual(resp_tel.status_code, 200)
            data = json.loads(resp_tel.body.decode("utf-8"))
            self.assertIn("exness", data)
            self.assertIn("quarantined_setups", data)
            self.assertIn("news_events_count", data)

            resp_ui = main.serve_warroom_ui()
            self.assertEqual(resp_ui.status_code, 200)


if __name__ == "__main__":
    unittest.main()
