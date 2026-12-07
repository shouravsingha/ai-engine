"""
Master Orchestrator — Module 6.1
The central coordinator for the Disciplined XAUUSDm Scalping & Intraday Trading Engine.

Architecture Flow:
1. Startup: CrashRecovery reconciles live MT5 positions with SQLite.
2. Background Event Loop (every poll_interval_seconds):
   - Refreshes MT5 account balance & open positions
   - Pulls M1, M5, M15, H1 candles from MT5
   - On every new candle close: TradeManager executes partials, cost-covered BE, trailing stops, time stops
   - Position & Pre-Trade Shield audit: Session, spread, news blackout, daily limits, position cap
   - Regime Detector: ADX + EMA slope (Trend, Range, Skip, Chop)
   - Strategy Layer: Scans for Pullback, Sweep, Breakout
   - Gemini Brain: Proposes structured setup (or deterministic candidate)
   - Rules Engine: Deterministically validates proposal (the hard VETO gate)
   - Position Sizer: Sizes lots strictly to equity risk %
   - Execution: Fires order to MT5 with retries, slippage limit, and SL verification
   - Journal: Logs decisions, trades, and MAE/MFE to SQLite
"""

import os
import time
import threading
from datetime import datetime, timezone, time as dt_time
from typing import Dict, Any, List, Optional
import pandas as pd

from app.config import cfg
from app.data.db_manager import DatabaseManager
from app.data.market_data import compute_market_snapshot, analyze_d1_bias_and_liquidity, detect_h4_supply_demand_zones
from app.data.chart_exporter import export_mtf_chart_data
from app.data.news_calendar import NewsCalendar
from app.strategy.pre_trade_shield import PreTradeShield
from app.strategy.regime_detector import RegimeDetector
from app.strategy.strategy_layer import StrategyLayer
from app.strategy.rules_engine import RulesEngine
from app.core.gemini_brain import GeminiBrain
from app.core.telegram_bot import TelegramSentinelBot
from app.trading.exness_bridge import ExnessBridge
from app.trading.position_sizer import PositionSizer
from app.trading.trade_manager import TradeManager
from app.trading.risk_manager import RiskManager
from app.recovery.crash_recovery import CrashRecovery
from app.learning.analytics import AnalyticsEngine
from app.learning.strategy_evolver import StrategyEvolver
from app.learning.journal import TradeJournal
from app.learning.hq_learner import HQLearner


class MasterOrchestrator:
    def __init__(self):
        self.is_running = False
        self.is_paused = False
        self.symbol = cfg.symbol
        self.system_logs: List[str] = []

        # 1. Database & Core Infrastructure
        self.db = DatabaseManager()
        self.news = NewsCalendar()
        self.shield = PreTradeShield(news_calendar=self.news)
        self.regime = RegimeDetector()
        self.strategy = StrategyLayer()
        self.rules = RulesEngine()
        self.gemini = GeminiBrain()
        self.sizer = PositionSizer()
        self.exness = ExnessBridge()
        self.analytics = AnalyticsEngine(db_manager=self.db)
        self.journal = TradeJournal(db=self.db)
        self.trade_manager = TradeManager(bridge=self.exness, journal=self.journal)
        self.recovery = CrashRecovery(db_manager=self.db, trade_manager=self.trade_manager)
        self.evolver = StrategyEvolver(journal=self.journal)
        self.hq_learner = HQLearner(db=self.db, analytics=self.analytics)
        self.risk_manager = RiskManager(kill_switch_dd_pct=cfg.circuit_breaker.kill_switch_drawdown_pct)
        self._mt5_disconnect_alerted = False

        # 2. Telegram Bot
        self.telegram = TelegramSentinelBot(command_handler=self.handle_telegram_command)

        # 3. Candle State & Lifecycle Tracking
        self._last_m1_ts: int = 0
        self._last_m5_ts: Dict[str, int] = {}
        self._last_m15_ts_map: Dict[str, int] = {}
        self._last_daily_report_day: str = ""
        self._pending_limit_tickets: Dict[int, Dict[str, Any]] = {}
        self._veto_log_cache: Dict[str, int] = {}
        self._gemini_eval_cache: Dict[str, int] = {}

        # Startup Crash Recovery Reconcile
        self.reconcile_startup_state()

    @staticmethod
    def _is_gemini_api_failure(reason: str) -> bool:
        """Returns True when Gemini failed due to HTTP/quota/network issues rather than an active AI veto."""
        r = str(reason or "").lower()
        markers = (
            "returned status",
            "quota",
            "api error",
            "api exception",
            "timed out",
            "fallback",
            "empty",
            "failed",
            "not configured",
        )
        return any(m in r for m in markers)

    def _validate_and_size_candidate(
        self,
        proposal: Dict[str, Any],
        trade_style: str,
        htf_bias: str,
        snapshot_m5: Dict[str, Any],
        curr_spread: float,
        atr_14: float,
        symbol: str,
        open_positions: List[Dict[str, Any]],
        current_equity: float
    ):
        """Runs deterministic RulesEngine + PositionSizer checks on a proposal."""
        validation = self.rules.validate_proposal(
            proposal=proposal,
            style=trade_style,
            htf_bias=htf_bias,
            current_price=snapshot_m5.get("last_close", proposal.get("entry", 0.0)),
            current_spread=curr_spread,
            atr_14=atr_14,
            swing_high=snapshot_m5.get("swing_high"),
            swing_low=snapshot_m5.get("swing_low"),
            symbol=symbol,
            open_positions=open_positions
        )
        if not validation.get("approved"):
            return validation, None, "RULES", validation.get("reason", "Vetoed")

        sizing = self.sizer.calculate_lots(
            account_equity=current_equity,
            entry=validation["entry"],
            sl=validation["sl"],
            style=trade_style,
            symbol=symbol
        )
        if not sizing.get("approved"):
            return validation, sizing, "SIZING", sizing.get("reason", "Sizing vetoed")

        return validation, sizing, "", ""

    def _log_veto_once(self, cache_key: str, candle_ts: int, message: str, telegram_alert: Optional[str] = None):
        """Logs a veto message at most once per candle timestamp to avoid loop log spam."""
        if not hasattr(self, "_veto_log_cache"):
            self._veto_log_cache = {}
        if self._veto_log_cache.get(cache_key) == candle_ts:
            return
        self._veto_log_cache[cache_key] = candle_ts
        self.log(message)
        if telegram_alert:
            self.telegram.send_veto_alert(telegram_alert)

    def log(self, message: str):
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{now_str}] {message}"
        print(entry)
        self.system_logs.insert(0, entry)
        if len(self.system_logs) > 60:
            self.system_logs.pop()

    def reconcile_startup_state(self):
        """Reconciles live MT5 open positions and stale DB OPEN rows on startup."""
        self.exness.refresh_balance()
        rec_res = self.recovery.reconcile_and_resume(self.exness.open_positions)
        if rec_res.get("recovered_count", 0) > 0 or rec_res.get("adopted_count", 0) > 0:
            self.log(f"🛡️ Crash Recovery Complete: {rec_res['recovered_count']} position(s) recovered, {rec_res['adopted_count']} adopted.")

        if self.exness.connected and self.exness.live_terminal:
            self._reconcile_stale_db_open_trades(self.exness.open_positions)

    def _reconcile_stale_db_open_trades(self, open_positions: List[Dict[str, Any]]):
        """Closes any zombie SQLite OPEN rows that are no longer open on MT5."""
        try:
            open_db = self.db.get_open_trades()
            if not open_db:
                return
            live_tickets = {int(p.get("ticket")) for p in open_positions if p.get("ticket")}
            pending_tickets = {int(o.get("ticket")) for o in self.exness.get_pending_orders() if o.get("ticket")}
            active_tickets = live_tickets | pending_tickets
            stale_rows = [r for r in open_db if int(r["ticket"]) not in active_tickets]
            if not stale_rows:
                return

            deals_by_pos = self.exness.get_closed_position_deals(since_hours=168)
            reconciled = 0
            for row in stale_rows:
                tkt = int(row["ticket"])
                deal = deals_by_pos.get(tkt)
                if deal:
                    self.db.record_trade_close(
                        ticket=tkt,
                        close_price=deal["close_price"],
                        profit=deal["profit"],
                        status=deal["status"],
                        close_reason=deal["close_reason"]
                    )
                else:
                    self.db.record_trade_close(
                        ticket=tkt,
                        close_price=float(row.get("entry_price") or 0.0),
                        profit=0.0,
                        status="CLOSED_STALE",
                        close_reason="Reconciled stale OPEN row (not active on MT5)"
                    )
                reconciled += 1
            if reconciled:
                self.log(f"🧹 DB Reconciliation: Settled {reconciled} stale OPEN trade record(s).")
        except Exception:
            pass

    def fetch_rates(self, timeframe: str, symbol: Optional[str] = None, count: int = 100) -> pd.DataFrame:
        """Fetches candles directly from local MT5 or fallback storage."""
        target_sym = symbol or self.symbol
        try:
            import MetaTrader5 as mt5
            tf_map = {
                "M1": mt5.TIMEFRAME_M1,
                "M5": mt5.TIMEFRAME_M5,
                "M15": mt5.TIMEFRAME_M15,
                "H1": mt5.TIMEFRAME_H1,
                "H4": mt5.TIMEFRAME_H4,
                "D1": mt5.TIMEFRAME_D1,
            }
            if tf_map.get(timeframe) is not None:
                rates = mt5.copy_rates_from_pos(target_sym, tf_map[timeframe], 0, count)
                if rates is not None and len(rates) > 0:
                    df = pd.DataFrame(rates)
                    return df
        except Exception:
            pass

        # Fallback to SQLite stored candles
        return self.db.get_candles_df(target_sym, timeframe, limit=count)

    def handle_telegram_command(self, cmd: str) -> str:
        """Handles remote commands via Telegram bot."""
        c = cmd.lower().strip()
        if "/status" in c:
            self.exness.refresh_balance()
            active_cnt = len(self.exness.open_positions)
            conn_str = "CONNECTED" if self.exness.connected else "DISCONNECTED"
            paused_str = "PAUSED" if self.is_paused else "ACTIVE"
            gold_open = self.shield.is_gold_active()
            mode_str = "GOLD (Primary Session)" if gold_open else "CRYPTO FALLBACK (BTC/ETH 24/7)"
            return (
                f"🏛️ <b>AI Engine Status:</b> {paused_str}\n"
                f"Active Mode: <b>{mode_str}</b>\n"
                f"Primary Symbol: <code>{self.symbol}</code>\n"
                f"MT5 Terminal: <b>{conn_str}</b> (#{self.exness.account_id})\n"
                f"Balance: <b>${self.exness.balance:,.2f}</b> | Equity: <b>${self.exness.equity:,.2f}</b>\n"
                f"Open Positions: <b>{active_cnt}</b>\n"
                f"Daily Trades Today: <b>{self.shield.daily_trade_count}</b> / {cfg.daily_limits.max_trades_per_day}\n"
                f"Daily PnL: <b>${self.shield.daily_realized_pnl:+,.2f}</b>"
            )
        elif "/pause" in c:
            self.is_paused = True
            return "⏸️ Engine PAUSED: Monitoring continues, but no new orders will be opened."
        elif "/resume" in c:
            self.is_paused = False
            return "▶️ Engine RESUMED: Live order generation active."
        elif "/closeall" in c:
            res = self.exness.close_all_positions()
            return f"🚨 EMERGENCY FLATTEN: Closed {res.get('total_closed', 0)} position(s)."
        elif "/report" in c:
            stats = self.analytics.compute_daily_performance()
            return self.analytics.format_daily_telegram_report(stats)
        elif "/suggest" in c:
            sugg = self.analytics.suggest_threshold_adjustments()
            if not sugg.get("ready"):
                return f"ℹ️ {sugg.get('message')}"
            rec_text = "\n• ".join(sugg.get("recommendations", []))
            return (
                f"🧪 <b>MAE / MFE Quantitative Suggestions:</b>\n"
                f"Sample: {sugg['sample_size']} closed trades\n"
                f"Avg Winner MAE: {sugg.get('avg_winner_mae_r', 0.0):.2f}R (${sugg['avg_winner_mae']:.2f})\n"
                f"Avg Loser MFE: {sugg.get('avg_loser_mfe_r', 0.0):.2f}R (${sugg['avg_loser_mfe']:.2f})\n\n"
                f"Recommendations:\n• {rec_text}"
            )
        elif c.startswith("/hq_apply"):
            parts = c.split()
            pid = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
            res = self.hq_learner.apply_proposal(proposal_id=pid)
            if res.get("status") == "applied":
                return (
                    f"✅ <b>HQ PROPOSAL #{res['proposal_id']} APPLIED</b>\n"
                    f"<code>{res['param_path']}</code>: {res['previous_value']} → <b>{res['applied_value']}</b>\n"
                    f"Backup saved; use <code>/hq_rollback</code> to revert anytime."
                )
            return f"ℹ️ HQ Apply: {res.get('message', res.get('status'))}"
        elif c.startswith("/hq_rollback"):
            res = self.hq_learner.rollback_last_proposal()
            if res.get("status") == "rolled_back":
                return f"↩️ <b>HQ ROLLED BACK</b> proposal #{res['proposal_id']} (<code>{res['param_path']}</code>)."
            return f"ℹ️ HQ Rollback: {res.get('message', res.get('status'))}"
        elif c.startswith("/hq"):
            report = self.hq_learner.run_nightly_audit(force=True)
            return report.get("summary_text") or self.hq_learner.format_telegram_hq_brief(report)
        return ""

    def sync_closed_trades(self, open_positions: List[Dict[str, Any]], pending_orders: Optional[List[Dict[str, Any]]] = None):
        """
        Reconciles pending limit fills/expiries and tickets that were tracked in TradeManager
        but are no longer open on MT5. Updates SQLite, PreTradeShield, and sends Telegram alerts.
        """
        if not (self.exness.connected and self.exness.live_terminal):
            return

        live_pos_by_ticket = {int(p.get("ticket")): p for p in open_positions if p.get("ticket")}
        pending_tickets = {int(o.get("ticket")) for o in (pending_orders or []) if o.get("ticket")}
        pending_map = getattr(self, "_pending_limit_tickets", None)
        if pending_map is None:
            pending_map = {}
            self._pending_limit_tickets = pending_map

        # Reconcile pending limit orders (fill vs expiration)
        for p_tkt in list(pending_map.keys()):
            meta = pending_map[p_tkt]
            if p_tkt in live_pos_by_ticket:
                pos_live = live_pos_by_ticket[p_tkt]
                fill_p = float(pos_live.get("open_price") or meta["entry_price"])
                self.trade_manager.register_trade(
                    ticket=p_tkt,
                    style=meta["style"],
                    entry_price=fill_p,
                    sl=meta["sl"],
                    tp=meta["tp"],
                    side=meta["side"],
                    volume=float(pos_live.get("volume") or meta["volume"])
                )
                self.db.record_trade_open({
                    "ticket": p_tkt,
                    "decision_id": meta["decision_id"],
                    "symbol": meta["symbol"],
                    "side": meta["side"],
                    "volume": float(pos_live.get("volume") or meta["volume"]),
                    "entry_price": fill_p,
                    "stop_loss": meta["sl"],
                    "take_profit": meta["tp"],
                    "setup_type": meta["setup_type"],
                    "session": meta["session"],
                    "regime": meta["regime"],
                    "spread_at_entry": meta["spread_at_entry"],
                    "magic_number": meta["magic_number"]
                })
                self.log(f"✅ LIMIT ORDER FILLED #{p_tkt} [{meta['symbol']}]: {meta['side']} @ {fill_p}")
                pending_map.pop(p_tkt, None)
            elif p_tkt not in pending_tickets:
                self.log(f"⌛ Pending Limit Order #{p_tkt} [{meta['symbol']}] expired/cancelled before fill.")
                pending_map.pop(p_tkt, None)

        if not self.trade_manager.managed_trades:
            return

        live_tickets = set(live_pos_by_ticket.keys()) | pending_tickets
        closed_tickets = [tkt for tkt in list(self.trade_manager.managed_trades.keys()) if tkt not in live_tickets]
        if not closed_tickets:
            return

        deals_by_pos = self.exness.get_closed_position_deals(since_hours=48)
        for tkt in closed_tickets:
            state = self.trade_manager.managed_trades.pop(tkt, None)
            if not state:
                continue

            deal = deals_by_pos.get(tkt)
            if deal:
                close_price = deal["close_price"]
                profit = deal["profit"]
                status = deal["status"]
                close_reason = deal["close_reason"]
                sym = deal.get("symbol") or self.symbol
            else:
                close_price = state.get("highest_favorable_price", state["entry_price"])
                profit = 0.0
                status = "CLOSED_UNKNOWN"
                close_reason = "Closed outside engine (deal history unavailable)"
                sym = self.symbol

            self.db.record_trade_close(
                ticket=tkt,
                close_price=close_price,
                profit=profit,
                status=status,
                close_reason=close_reason
            )
            if deal:
                self.shield.record_trade_settlement(pnl=profit, symbol=sym)
            risk_dist = max(state.get("risk_dist", 1.0), 0.01)
            gain = (close_price - state["entry_price"]) if state.get("side") == "BUY" else (state["entry_price"] - close_price)
            realized_r = round(gain / risk_dist, 2)

            self.log(f"🔔 Trade Settled #{tkt} [{sym}]: {status} | PnL: ${profit:+.2f} ({realized_r:+.2f}R)")
            try:
                pm = self.evolver.generate_trade_post_mortem(
                    trade_id=tkt,
                    symbol=sym,
                    side=state.get("side", "BUY"),
                    entry=state["entry_price"],
                    sl=state.get("initial_sl", state["entry_price"]),
                    tp=state.get("initial_tp", state["entry_price"]),
                    exit_price=close_price,
                    pnl=profit,
                    r_multiple=realized_r,
                    highest_favorable_price=state.get("highest_favorable_price")
                )
                self.log(f"🧪 Post-Mortem #{tkt}: {pm.get('verdict')} — {pm.get('findings', [''])[0]}")
                self.evolver.evaluate_setup_portfolio()
                if hasattr(self, "hq_learner"):
                    db_trade = None
                    try:
                        with self.db.get_connection() as conn:
                            db_trade = conn.execute(
                                "SELECT setup_type, session, regime, mae, mfe FROM trades WHERE ticket = ?",
                                (tkt,),
                            ).fetchone()
                    except Exception:
                        db_trade = None
                    hq_pm = self.hq_learner.record_trade_post_mortem(
                        ticket=tkt,
                        symbol=sym,
                        side=state.get("side", "BUY"),
                        entry=state["entry_price"],
                        sl=state.get("initial_sl", state["entry_price"]),
                        tp=state.get("initial_tp", state["entry_price"]),
                        exit_price=close_price,
                        pnl=profit,
                        realized_r=realized_r,
                        setup_type=(db_trade["setup_type"] if db_trade else None) or state.get("setup_type", "UNKNOWN"),
                        session=(db_trade["session"] if db_trade else None) or state.get("session", "UNKNOWN"),
                        regime=(db_trade["regime"] if db_trade else None) or state.get("regime", "UNKNOWN"),
                        mae_price=float(db_trade["mae"] or 0.0) if db_trade else 0.0,
                        mfe_price=float(db_trade["mfe"] or 0.0) if db_trade else 0.0,
                    )
                    self.log(f"🏛️ HQ Forensic #{tkt}: {hq_pm['verdict']} ({hq_pm['mfe_r']:.2f}R MFE)")
                    self.hq_learner.refresh_bucket_quarantines()
            except Exception:
                pass
            self.telegram.send_exit_alert({
                "symbol": sym,
                "realized_pnl": profit,
                "realized_r": realized_r,
                "close_reason": close_reason
            }, balance=self.exness.equity or self.exness.balance)

    def maybe_send_daily_report(self):
        """Sends automated daily performance + HQ learning brief once per UTC day (with catch-up)."""
        now_utc = datetime.now(timezone.utc)
        today_str = now_utc.strftime("%Y-%m-%d")
        if now_utc.hour >= cfg.journal.daily_report_hour_utc and self._last_daily_report_day != today_str:
            self._last_daily_report_day = today_str
            try:
                if hasattr(self, "hq_learner") and getattr(cfg.learning, "hq_learner_enabled", True):
                    replay_df = None
                    try:
                        replay_df = self.fetch_rates("M5", count=150, symbol=self.symbol)
                    except Exception:
                        replay_df = None
                    hq_report = self.hq_learner.run_nightly_audit(day_utc=today_str, replay_df=replay_df)
                    msg = hq_report.get("summary_text") or self.hq_learner.format_telegram_hq_brief(hq_report)
                else:
                    stats = self.analytics.compute_daily_performance()
                    msg = self.analytics.format_daily_telegram_report(stats)
                self.telegram.send_message(msg, force=True)
                self.db.backup_database()
            except Exception:
                pass

    def run_cycle(self):
        """Executes one iteration of the quantitative trading loop."""
        # 1. Refresh MT5 State, Watchdog, Kill-Switch & Reconcile Closed Trades
        self.exness.refresh_balance()
        if not self.exness.connected:
            if not self._mt5_disconnect_alerted:
                self._mt5_disconnect_alerted = True
                self.log("⚠️ WATCHDOG: MT5 terminal disconnected!")
                self.telegram.send_message("⚠️ <b>WATCHDOG ALERT:</b> MT5 terminal disconnected!", force=True)
        else:
            if self._mt5_disconnect_alerted:
                self.log("✅ WATCHDOG: MT5 terminal reconnected!")
                self.telegram.send_message("✅ <b>WATCHDOG RECOVERY:</b> MT5 terminal reconnected!", force=True)
            self._mt5_disconnect_alerted = False

        current_equity = self.exness.equity if self.exness.equity > 0 else self.exness.balance
        if current_equity > 0:
            self.risk_manager.update_account_state(current_equity, self.exness.balance)
            ks = self.risk_manager.evaluate_kill_switch(current_equity)
            if ks.get("kill_switch") and not self.is_paused:
                self.is_paused = True
                self.exness.close_all_positions()
                self.log(ks["reason"])
                self.telegram.send_message(ks["reason"], force=True)
                return

        open_positions = self.exness.open_positions
        pending_orders = self.exness.get_pending_orders()
        self.sync_closed_trades(open_positions, pending_orders=pending_orders)
        self.maybe_send_daily_report()

        # 1.5 REAL-TIME VIRTUAL SCALP HARVESTER (Evaluated on EVERY 2.0s poll tick!)
        # Immediately banks profit or cuts catastrophic loss without waiting for candle close
        if open_positions:
            rt_actions = self.trade_manager.evaluate_realtime_virtual_scalp(open_positions)
            for act in rt_actions:
                atype = act.get("action")
                tkt = act.get("ticket")
                if atype == "close_position" and tkt:
                    pos_data = next((p for p in open_positions if p.get("ticket") == tkt), {})
                    sym = pos_data.get("symbol", self.symbol)
                    cl_res = self.exness.close_position(tkt)
                    if cl_res.get("status") == "success":
                        self.log(f"⚡ Real-time Scalp Closed #{tkt} [{sym}]: {act['reason']}")
                        self.telegram.send_exit_alert({
                            "symbol": sym,
                            "realized_pnl": float(pos_data.get("profit", 0.0)),
                            "realized_r": 1.5,
                            "close_reason": act["reason"]
                        }, balance=self.exness.equity or self.exness.balance)
            # Refresh open positions after any real-time closes
            if rt_actions:
                self.exness.refresh_balance()
                open_positions = self.exness.open_positions

        # 2. Check for New Candle Close & Execute Trade Manager for ALL open positions
        if open_positions:
            # Realtime Friday Weekend Metals Safeguard:
            if getattr(cfg.sessions, "auto_flatten_friday_metals", True):
                now_utc_check = datetime.now(timezone.utc)
                flatten_t = getattr(cfg.sessions, "friday_flatten_time_utc", dt_time(21, 30))
                if now_utc_check.weekday() == 4 and dt_time(now_utc_check.hour, now_utc_check.minute) >= flatten_t:
                    for p in list(open_positions):
                        p_sym = str(p.get("symbol", self.symbol)).upper()
                        if "XAU" in p_sym or "GOLD" in p_sym or "XAG" in p_sym:
                            tkt = p.get("ticket")
                            self.log(f"🛡️ FRIDAY AUTO-FLATTEN #{tkt} [{p_sym}]: Closing position before weekend market close.")
                            self.exness.close_position(tkt)
                            self.telegram.send_exit_alert(tkt, f"Friday Auto-Flatten [{p_sym}] before weekend close.")
                    self.exness.refresh_balance()
                    open_positions = self.exness.open_positions

            # AUTOMATIC MANAGEMENT FOR ALL TRADES:
            # Both manual user trades and bot trades are monitored and protected by Trade Manager + Gemini AI Brain.
            engine_positions = open_positions

            positions_by_symbol: Dict[str, list] = {}
            for pos in engine_positions:
                sym = pos.get("symbol", self.symbol)
                positions_by_symbol.setdefault(sym, []).append(pos)

            for sym, sym_positions in positions_by_symbol.items():
                df_sym_m5 = self.fetch_rates("M5", count=60, symbol=sym)
                if df_sym_m5.empty or len(df_sym_m5) < 5:
                    continue

                c_time_col = "time" if "time" in df_sym_m5.columns else "timestamp"
                latest_m5_ts = int(df_sym_m5.iloc[-1].get(c_time_col, 0))
                last_ts = self._last_m5_ts.get(sym, 0)
                is_new_m5_close = (latest_m5_ts != last_ts) and (last_ts > 0)
                self._last_m5_ts[sym] = latest_m5_ts

                # Separate scalp (M5) vs intraday (M15) positions
                scalp_positions = [
                    p for p in sym_positions
                    if self.trade_manager.managed_trades.get(p.get("ticket"), {}).get("style", "scalp") != "intraday"
                ]
                intraday_positions = [
                    p for p in sym_positions
                    if self.trade_manager.managed_trades.get(p.get("ticket"), {}).get("style", "scalp") == "intraday"
                ]

                is_new_m15_close = False
                df_sym_m15 = pd.DataFrame()
                if intraday_positions:
                    df_sym_m15 = self.fetch_rates("M15", count=60, symbol=sym)
                    if not df_sym_m15.empty and len(df_sym_m15) >= 5:
                        m15_col = "time" if "time" in df_sym_m15.columns else "timestamp"
                        latest_m15_ts = int(df_sym_m15.iloc[-1].get(m15_col, 0))
                        last_m15 = self._last_m15_ts_map.get(sym, 0)
                        is_new_m15_close = (latest_m15_ts != last_m15) and (last_m15 > 0)
                        self._last_m15_ts_map[sym] = latest_m15_ts

                if not is_new_m5_close and not is_new_m15_close:
                    continue

                curr_sym_spread = 0.25 if sym == self.symbol else (20.0 if "BTC" in sym else 2.0)
                try:
                    import MetaTrader5 as mt5
                    t_now = mt5.symbol_info_tick(sym)
                    if t_now:
                        curr_sym_spread = round(t_now.ask - t_now.bid, 2)
                except Exception:
                    pass

                rolling_avg_spread = self.shield.get_rolling_avg_spread(symbol=sym)
                tm_actions = []

                if is_new_m5_close and scalp_positions:
                    snapshot_sym = compute_market_snapshot(df_sym_m5, current_spread=curr_sym_spread)
                    sym_atr = snapshot_sym.get("atr_14", 2.0)
                    of_m5 = self.strategy.orderflow.analyze_orderflow(df_sym_m5)
                    tm_actions.extend(self.trade_manager.evaluate_candle_close(
                        open_positions=scalp_positions,
                        df_candles=df_sym_m5,
                        current_spread=curr_sym_spread,
                        rolling_avg_spread=rolling_avg_spread,
                        atr_14=sym_atr,
                        of_data=of_m5
                    ))

                if is_new_m15_close and intraday_positions and not df_sym_m15.empty:
                    snapshot_m15 = compute_market_snapshot(df_sym_m15, current_spread=curr_sym_spread)
                    m15_atr = snapshot_m15.get("atr_14", 2.0)
                    of_m15 = self.strategy.orderflow.analyze_orderflow(df_sym_m15)
                    tm_actions.extend(self.trade_manager.evaluate_candle_close(
                        open_positions=intraday_positions,
                        df_candles=df_sym_m15,
                        current_spread=curr_sym_spread,
                        rolling_avg_spread=rolling_avg_spread,
                        atr_14=m15_atr,
                        of_data=of_m15
                    ))
                    sym_atr = m15_atr

                for act in tm_actions:
                    atype = act.get("action")
                    tkt = act.get("ticket")
                    pos_data = next((p for p in sym_positions if p.get("ticket") == tkt), {})

                    # HUMAN-LIKE AI SUPERVISOR (optional):
                    # Disabled by default so SL protection / breakeven runs deterministically in 0ms without quota risk.
                    if atype in ("modify_sl", "partial_close") and getattr(cfg.gemini, "supervise_trade_management", False) and self.gemini.is_configured():
                        gemini_eval = self.gemini.evaluate_trade_management(
                            trade_info={
                                "ticket": tkt,
                                "symbol": sym,
                                "side": pos_data.get("side"),
                                "volume": act.get("volume", pos_data.get("volume")),
                                "entry_price": pos_data.get("open_price"),
                                "current_price": pos_data.get("current_price"),
                                "current_sl": pos_data.get("sl"),
                                "proposed_sl": act.get("new_sl"),
                                "profit": pos_data.get("profit")
                            },
                            market_context={
                                "spread": curr_sym_spread,
                                "atr_14": sym_atr,
                                "reason": act.get("reason"),
                                "action": atype
                            }
                        )

                        reason_str = str(gemini_eval.get("reasoning", ""))
                        if not gemini_eval.get("approved"):
                            if self._is_gemini_api_failure(reason_str):
                                self.log(f"🧠 Gemini Fallback: Proceeding with {atype} #{tkt} (Gemini returned {reason_str})")
                            else:
                                self.log(f"🧠 Gemini Supervisor: HOLD #{tkt} ({pos_data.get('volume')} lots). Vetoed {atype}. Reason: {gemini_eval.get('reasoning')}")
                                continue

                    if atype == "partial_close":
                        c_res = self.exness.close_partial_position(tkt, act["volume"])
                        if c_res.get("status") == "success":
                            self.log(f"💰 Partial Profit #{tkt} [{sym}]: {act['volume']} lots closed. {act['reason']}")
                            self.telegram.send_partial_alert(tkt, act["volume"], act["reason"])

                    elif atype == "modify_sl":
                        m_res = self.exness.modify_position_sl_tp(tkt, act["new_sl"], act.get("new_tp", 0.0))
                        if m_res.get("status") == "success":
                            self.log(f"🛡️ SL Modified #{tkt} [{sym}]: Moved to {act['new_sl']}. {act['reason']}")
                            self.telegram.send_breakeven_alert(tkt, act["new_sl"], act["reason"])

                    elif atype == "close_position":
                        cl_res = self.exness.close_position(tkt)
                        if cl_res.get("status") == "success":
                            self.log(f"⚡ Position #{tkt} [{sym}] Closed: {act['reason']}")

        # 3. If Paused or at Max Open Positions, skip order generation
        if self.is_paused:
            return

        # Cancel stale unfilled pending limit orders
        if getattr(cfg.execution, "use_limit_orders_for_pullback", True):
            stale_bars = getattr(cfg.execution, "pending_order_expiry_bars", 6)
            self.exness.cancel_stale_pending_orders(max_age_seconds=stale_bars * 300)
            pending_orders = self.exness.get_pending_orders()

        # Include active pending limit orders in exposure checks so duplicate limit orders cannot stack
        all_exposure = list(open_positions) + list(pending_orders)

        if len(all_exposure) >= cfg.daily_limits.max_open_positions:
            return

        # 4. Determine Active Symbols: Scan Gold + all configured Crypto Fallback symbols
        symbols_to_scan: List[str] = []
        if self.shield.is_gold_active() or "XAU" in self.symbol.upper():
            symbols_to_scan.append("XAUUSDm")
        if cfg.crypto_fallback.enabled:
            for c_sym in cfg.crypto_fallback.symbols:
                if c_sym not in symbols_to_scan:
                    symbols_to_scan.append(c_sym)
        if not symbols_to_scan and self.symbol:
            symbols_to_scan.append(self.symbol)

        if not symbols_to_scan:
            return

        # 5. Scan Eligible Symbols for Setups
        for target_symbol in symbols_to_scan:
            # Dedicated per-symbol slot capacity check (includes pending limit orders!)
            is_crypto_sym = "BTC" in target_symbol.upper() or "ETH" in target_symbol.upper()
            sym_curr_pos = [p for p in all_exposure if str(p.get("symbol", "")).upper() == target_symbol.upper()]
            if is_crypto_sym:
                max_crypto_sym = getattr(cfg.daily_limits, "max_open_crypto_positions", 2)
                if len(sym_curr_pos) >= max_crypto_sym:
                    continue
            else:
                max_gold_sym = getattr(cfg.daily_limits, "max_open_gold_positions", 4)
                if len(sym_curr_pos) >= max_gold_sym:
                    continue

            # Pull Candles for target symbol
            df_m1 = self.fetch_rates("M1", count=60, symbol=target_symbol)
            df_m5 = self.fetch_rates("M5", count=60, symbol=target_symbol)
            df_m15 = self.fetch_rates("M15", count=60, symbol=target_symbol)
            df_h1 = self.fetch_rates("H1", count=60, symbol=target_symbol)
            df_h4 = self.fetch_rates("H4", count=40, symbol=target_symbol)
            df_d1 = self.fetch_rates("D1", count=20, symbol=target_symbol)

            if df_m5.empty or len(df_m5) < 15:
                continue

            # Current spread & market snapshot
            curr_spread = 0.25 if target_symbol == self.symbol else (20.0 if "BTC" in target_symbol else 2.0)
            try:
                import MetaTrader5 as mt5
                t_now = mt5.symbol_info_tick(target_symbol)
                if t_now:
                    curr_spread = round(t_now.ask - t_now.bid, 2)
            except Exception:
                pass

            self.shield.add_spread_sample(curr_spread, symbol=target_symbol)
            rolling_avg_spread = self.shield.get_rolling_avg_spread(symbol=target_symbol)

            # Pre-Trade Shield Audit (includes pending limit orders in exposure check)
            shield_res = self.shield.evaluate_shield(
                current_equity=current_equity,
                current_spread=curr_spread,
                open_positions=all_exposure,
                symbol=target_symbol,
                proposed_trade_style="scalp"
            )

            if not shield_res["passed"]:
                continue

            # Regime Detector
            regime_data = self.regime.classify_regime(df_m15)
            if regime_data.get("regime") == "SKIP":
                if (not is_crypto_sym) or (not getattr(cfg.scalp_engine, "use_virtual_sl_tp", True)):
                    continue
                regime_data["regime"] = "RANGE"

            # Market snapshot & ATR
            snapshot_m5 = compute_market_snapshot(df_m5, current_spread=curr_spread)
            atr_14 = snapshot_m5.get("atr_14", 2.0)
            live_price = snapshot_m5.get("last_close")

            # Multi-Timeframe Master Pipeline (D1 -> H4 -> H1 -> M15 -> M5 -> M1)
            mtf_candidates = []
            mtf_context = {}

            if not df_d1.empty and not df_h4.empty and len(df_d1) >= 2 and len(df_h4) >= 10:
                try:
                    d1_res = analyze_d1_bias_and_liquidity(df_d1, current_price=live_price)
                    h4_res = detect_h4_supply_demand_zones(df_h4, current_price=live_price)
                    h1_res = self.strategy.analyze_h1_trend_and_fvg(df_h1, current_price=live_price)
                    m15_res = self.strategy.analyze_m15_breakout_and_reversals(df_m15, current_price=live_price)

                    mtf_context = {
                        "d1_bias": d1_res,
                        "h4_zones": h4_res,
                        "h1_trend_fvg": h1_res,
                        "m15_structure": m15_res
                    }

                    # Export real-time MTF levels to MT5 on-chart indicator
                    try:
                        m5_conf_eval = self.strategy.evaluate_m5_confirmation(df_m5, expected_bias="BUY", current_price=live_price)
                        m1_trig_eval = self.strategy.evaluate_m1_precision_trigger(df_m1, expected_bias="BUY", current_price=live_price)
                        active_sym_trade = next((p for p in open_positions if p.get("symbol") == target_symbol), None)
                        export_mtf_chart_data(
                            symbol=target_symbol,
                            d1_data=d1_res,
                            h4_data=h4_res,
                            h1_data=h1_res,
                            m15_data=m15_res,
                            m5_data=m5_conf_eval,
                            m1_data=m1_trig_eval,
                            active_trade=active_sym_trade
                        )
                    except Exception:
                        pass

                    # 1. Scalping Setups (M5 Confirmation + M1 Trigger)
                    scalp_cand = self.strategy.scan_mtf_master_pipeline(
                        df_d1=df_d1,
                        df_h4=df_h4,
                        df_h1=df_h1,
                        df_m15=df_m15,
                        df_m5=df_m5,
                        df_m1=df_m1,
                        current_price=live_price,
                        style="scalp"
                    )
                    # 2. Intraday Setups (M15 Confirmation + M5 Trigger)
                    intraday_cand = self.strategy.scan_mtf_master_pipeline(
                        df_d1=df_d1,
                        df_h4=df_h4,
                        df_h1=df_h1,
                        df_m15=df_m15,
                        df_m5=df_m5,
                        df_m1=df_m1,
                        current_price=live_price,
                        style="intraday"
                    )
                    mtf_candidates = scalp_cand + intraday_cand
                except Exception as e:
                    self.log(f"⚠️ MTF Pipeline error [{target_symbol}]: {e}")

            # Strategy Layer Scan (standard setups + regime awareness)
            standard_candidates = self.strategy.scan_opportunities(df_h1, df_m15, df_m5, df_m1=df_m1, style="scalp", regime_data=regime_data, symbol=target_symbol)
            candidates = mtf_candidates + standard_candidates
            if not candidates:
                continue

            # Filter candidates by HQ allowed_setups whitelist if configured
            allowed_setups = [str(s).upper() for s in (getattr(cfg.strategy, "allowed_setups", None) or [])]
            if allowed_setups:
                candidates = [c for c in candidates if str(c.get("setup_type", "")).upper() in allowed_setups]
            if not candidates:
                continue

            # Apply Empirical Session-Adaptive & Regime Edge Ranking
            from app.data.market_data import get_session_label
            curr_sess_label = get_session_label().get("session", "LONDON")
            candidates = self.strategy.rank_candidates_by_session(
                candidates,
                session=curr_sess_label,
                symbol=target_symbol,
                regime=regime_data.get("regime")
            )

            htf_data = self.strategy.evaluate_htf_bias(df_h1, df_m15)
            executed_trade = False
            m5_ts_col = "time" if "time" in df_m5.columns else "timestamp"
            m5_candle_ts = int(df_m5.iloc[-1].get(m5_ts_col, 0)) if not df_m5.empty else 0
            if not hasattr(self, "_veto_log_cache"):
                self._veto_log_cache = {}
            if not hasattr(self, "_gemini_eval_cache"):
                self._gemini_eval_cache = {}

            for candidate in candidates:
                setup_name = str(candidate.get("setup_type", "UNKNOWN"))
                if getattr(cfg.learning, "enable_auto_quarantine", True) and self.evolver.is_setup_quarantined(setup_name):
                    continue
                if hasattr(self, "hq_learner"):
                    bucket_session = shield_res.get("session") or curr_sess_label
                    q_reason = self.hq_learner.is_bucket_quarantined(target_symbol, setup_name, bucket_session)
                    if q_reason:
                        self._log_veto_once(f"HQ_Q:{target_symbol}:{setup_name}:{bucket_session}", m5_candle_ts, f"🛡️ {q_reason}")
                        continue

                rules_key = f"RULES:{target_symbol}:{setup_name}"
                sizing_key = f"SIZING:{target_symbol}:{setup_name}"
                gemini_key = f"GEMINI:{target_symbol}:{setup_name}"
                if (
                    self._veto_log_cache.get(rules_key) == m5_candle_ts
                    or self._veto_log_cache.get(sizing_key) == m5_candle_ts
                    or self._gemini_eval_cache.get(gemini_key) == m5_candle_ts
                ):
                    continue

                if mtf_context and candidate.get("tp"):
                    candidate["tp"] = self.strategy.align_tp_to_liquidity(
                        entry=float(candidate["entry"]),
                        sl=float(candidate["sl"]),
                        tp=float(candidate["tp"]),
                        side=str(candidate["bias"]),
                        mtf_context=mtf_context
                    )

                trade_style = candidate.get("style", "scalp")
                cand_htf_bias = htf_data["bias"]
                if setup_name.startswith("MTF_") or cand_htf_bias == "NEUTRAL":
                    cand_htf_bias = "BULLISH" if candidate["bias"] == "BUY" else "BEARISH"

                # Deterministic pre-check BEFORE calling Gemini so vetoed candles burn 0 API quota
                pre_val, pre_size, pre_stage, pre_reason = self._validate_and_size_candidate(
                    proposal=candidate,
                    trade_style=trade_style,
                    htf_bias=cand_htf_bias,
                    snapshot_m5=snapshot_m5,
                    curr_spread=curr_spread,
                    atr_14=atr_14,
                    symbol=target_symbol,
                    open_positions=all_exposure,
                    current_equity=current_equity
                )
                if pre_stage == "RULES":
                    self._log_veto_once(
                        rules_key,
                        m5_candle_ts,
                        f"🛑 VETO [{target_symbol} | {setup_name}]: {pre_reason}",
                        telegram_alert=f"[{target_symbol}] {pre_reason}"
                    )
                    continue
                if pre_stage == "SIZING":
                    self._log_veto_once(
                        sizing_key,
                        m5_candle_ts,
                        f"🛑 SIZING VETO [{target_symbol} | {setup_name}]: {pre_reason}"
                    )
                    continue

                # Gemini Brain Proposal (called at most once per M5 candle for pre-qualified setups)
                if self.gemini.is_configured() and candidate.get("setup_type") != "M1_FAST_SCALP":
                    self._gemini_eval_cache[gemini_key] = m5_candle_ts
                    proposal = self.gemini.generate_proposal(
                        symbol=target_symbol,
                        style=trade_style,
                        htf_bias=cand_htf_bias,
                        regime_data=regime_data,
                        market_snapshot=snapshot_m5,
                        setup_candidates=[candidate],
                        mtf_context=mtf_context
                    )
                    if not proposal.get("approved"):
                        if self._is_gemini_api_failure(str(proposal.get("reasoning", ""))):
                            proposal = dict(candidate)
                            proposal["approved"] = True
                            proposal["confidence"] = 85.0
                else:
                    proposal = dict(candidate)
                    proposal["approved"] = True
                    proposal["confidence"] = 85.0

                if not proposal.get("approved"):
                    continue

                # Final Deterministic Verification (Enforces "Gemini Proposes; Deterministic Code Decides")
                validation, sizing, veto_stage, veto_reason = self._validate_and_size_candidate(
                    proposal=proposal,
                    trade_style=trade_style,
                    htf_bias=cand_htf_bias,
                    snapshot_m5=snapshot_m5,
                    curr_spread=curr_spread,
                    atr_14=atr_14,
                    symbol=target_symbol,
                    open_positions=all_exposure,
                    current_equity=current_equity
                )
                if veto_stage == "RULES":
                    self._log_veto_once(
                        rules_key,
                        m5_candle_ts,
                        f"🛑 VETO [{target_symbol} | {setup_name}]: {veto_reason}",
                        telegram_alert=f"[{target_symbol}] {veto_reason}"
                    )
                    continue
                if veto_stage == "SIZING":
                    self._log_veto_once(
                        sizing_key,
                        m5_candle_ts,
                        f"🛑 SIZING VETO [{target_symbol} | {setup_name}]: {veto_reason}"
                    )
                    continue

                # Magic Number Assignment
                setup_type_tag = str(validation.get("setup_type", "PULLBACK")).lower()
                offset = cfg.execution.magic_offsets.get(f"{trade_style}_{setup_type_tag}", 1)
                magic_number = cfg.execution.magic_number_base + offset

                # Execution via Exness Bridge:
                # Virtual SL/TP (0.0 on broker) ONLY for fast scalping setups; structural setups send REAL SL/TP to MT5!
                setup_upper = str(validation.get("setup_type", "")).upper()
                is_fast_scalp_setup = setup_upper in ("M1_FAST_SCALP", "MTF_SCALP_PIPELINE")
                use_virtual = getattr(cfg.scalp_engine, "use_virtual_sl_tp", True) and is_fast_scalp_setup
                exec_sl = 0.0 if use_virtual else validation["sl"]
                exec_tp = 0.0 if use_virtual else validation["tp"]

                # Determine if Limit Pending Order should be used (for Pullback / FVG mitigation)
                use_limit = False
                if getattr(cfg.execution, "use_limit_orders_for_pullback", True):
                    if "PULLBACK" in setup_upper or "MITIGATION" in setup_upper:
                        use_limit = True

                exec_res = self.exness.execute_live_order(
                    symbol=target_symbol,
                    side=validation["bias"],
                    volume=sizing["lots"],
                    sl=exec_sl,
                    tp=exec_tp,
                    magic_number=magic_number,
                    comment=f"AI Engine {validation['setup_type']}",
                    is_limit_order=use_limit,
                    limit_price=validation.get("entry")
                )

                if exec_res.get("status") == "success":
                    ticket = exec_res["ticket"]
                    is_pending = bool(exec_res.get("is_pending", False))
                    exec_price = exec_res.get("price", validation["entry"])

                    # Record Decision in SQLite Database
                    dec_id = self.db.record_decision({
                        "symbol": target_symbol,
                        "timeframe": "M15" if trade_style == "intraday" else "M5",
                        "consensus_bias": validation["bias"],
                        "confidence": proposal.get("confidence", 85.0),
                        "agreement_count": len(validation.get("confluences", [])),
                        "trigger_reason": validation.get("setup_type", "SETUP"),
                        "entry_price": exec_price,
                        "stop_loss": validation["sl"],
                        "take_profit": validation["tp"],
                        "target_rrr": validation["rrr"],
                        "agent_votes": {"confluences": validation.get("confluences")},
                        "features_snapshot": {
                            "regime": regime_data,
                            "atr": atr_14,
                            "spread": curr_spread,
                            "orderflow": candidate.get("orderflow_summary")
                        },
                        "risk_status": "APPROVED",
                        "risk_reason": "Passed all pre-trade shield and deterministic rules",
                        "executed": True
                    })

                    sess_label = shield_res.get("session", "CRYPTO_24_7" if self.shield.is_crypto_symbol(target_symbol) else "London")

                    if is_pending:
                        self.log(f"⏳ PENDING LIMIT #{ticket} [{target_symbol}]: {validation['bias']} {sizing['lots']} lots @ {exec_price}. SL: {exec_sl}, TP: {exec_tp}")
                        self._pending_limit_tickets[int(ticket)] = {
                            "decision_id": dec_id,
                            "symbol": target_symbol,
                            "style": trade_style,
                            "side": validation["bias"],
                            "volume": sizing["lots"],
                            "entry_price": exec_price,
                            "sl": validation["sl"],
                            "tp": validation["tp"],
                            "setup_type": validation["setup_type"],
                            "session": sess_label,
                            "regime": regime_data.get("regime", "TREND"),
                            "spread_at_entry": curr_spread,
                            "magic_number": magic_number,
                        }
                    else:
                        self.log(f"🎉 ORDER EXECUTED #{ticket} [{target_symbol}]: {validation['bias']} {sizing['lots']} lots @ {exec_price}. SL: {exec_sl} (Virtual: {validation['sl']}), TP: {exec_tp} (Virtual: {validation['tp']})")

                        # Register in Trade Manager with actual trade_style
                        self.trade_manager.register_trade(
                            ticket=ticket,
                            style=trade_style,
                            entry_price=exec_price,
                            sl=validation["sl"],
                            tp=validation["tp"],
                            side=validation["bias"],
                            volume=sizing["lots"]
                        )

                        # Update M1 scalp cooldown tracker
                        if validation.get("setup_type") == "M1_FAST_SCALP":
                            c_ts = int(df_m1.iloc[-1].get("time", df_m1.iloc[-1].get("timestamp", time.time()))) if (df_m1 is not None and not df_m1.empty) else int(time.time())
                            self.strategy.record_m1_scalp_entry(target_symbol, c_ts)

                        self.db.record_trade_open({
                            "ticket": ticket,
                            "decision_id": dec_id,
                            "symbol": target_symbol,
                            "side": validation["bias"],
                            "volume": sizing["lots"],
                            "entry_price": exec_price,
                            "stop_loss": validation["sl"],
                            "take_profit": validation["tp"],
                            "setup_type": validation["setup_type"],
                            "session": sess_label,
                            "regime": regime_data.get("regime", "TREND"),
                            "spread_at_entry": curr_spread,
                            "magic_number": magic_number
                        })

                    # Send Telegram Alert
                    self.telegram.send_entry_alert({
                        "symbol": target_symbol,
                        "side": validation["bias"],
                        "setup_type": validation["setup_type"],
                        "entry_price": exec_price,
                        "stop_loss": validation["sl"],
                        "take_profit": validation["tp"],
                        "rrr": validation["rrr"],
                        "volume": sizing["lots"],
                        "dollar_risk": sizing["dollar_risk"],
                        "ticket": ticket,
                        "reasoning": proposal.get("reasoning", "Multi-confluence trigger")
                    })

                    executed_trade = True
                    break
                else:
                    self.log(f"⚠️ Order Failed [{target_symbol}]: {exec_res.get('message', 'Rejected by broker')}")

            if executed_trade:
                # Only execute one trade per cycle
                break

    def start_background_loop(self):
        """Starts the autonomous trading loop and Telegram listener."""
        if self.is_running:
            return
        self.is_running = True
        self.telegram.start_polling()
        self.log("🚀 Disciplined XAUUSDm Engine Started. Listening for market triggers...")

        def _worker():
            while self.is_running:
                try:
                    self.run_cycle()
                except Exception as e:
                    self.log(f"Cycle Exception: {str(e)}")
                time.sleep(cfg.poll_interval_seconds)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
