"""
HQ Auto-Learner Engine
======================
Closed-loop self-learning & safe adaptation engine:
1. Persists per-trade forensic post-mortems (R-normalized MAE/MFE + SL vs ATR).
2. Computes granular (Symbol x Setup x Session) Edge Matrix & Regime breakdown.
3. Enforces persistent, sample-guarded soft bucket auto-quarantine (never kills all setups).
4. Generates bounded, ReplayEngine-verified config proposals (Option A: 1-click apply,
   Option B toggle: auto-apply with 20-trade drawdown auto-rollback).
"""

import os
import shutil
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import yaml

from app.config import cfg, CONFIG_PATH, load_config
from app.data.db_manager import DatabaseManager, BACKUP_DIR
from app.learning.analytics import AnalyticsEngine


# Bounded tunable parameter whitelist: param_path -> (min_val, max_val, step)
ALLOWED_TUNABLE_PARAMS: Dict[str, Tuple[float, float, float]] = {
    "sl_tp.sl_structure_buffer_atr_min": (0.40, 0.85, 0.10),
    "trade_manager.scalp.be_trigger_r": (0.80, 1.30, 0.10),
    "sl_tp.tp_default_r_scalp": (1.20, 2.20, 0.20),
}

PROTECTED_SETUPS = {"ADOPTED_CRASH_RECOVERY"}


def _apply_cfg_in_memory(param_path: str, value: Any) -> Any:
    """Sets a dotted param path on the live singleton `cfg` and returns previous value."""
    parts = param_path.split(".")
    obj: Any = cfg
    for part in parts[:-1]:
        obj = getattr(obj, part)
    attr = parts[-1]
    prev = getattr(obj, attr)
    setattr(obj, attr, value)
    return prev


def _get_cfg_value(param_path: str) -> Any:
    """Reads a dotted param path from `cfg`."""
    obj: Any = cfg
    for part in param_path.split("."):
        obj = getattr(obj, part)
    return obj


class HQLearner:
    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        analytics: Optional[AnalyticsEngine] = None,
        config_path: str = CONFIG_PATH,
    ):
        self.db = db or DatabaseManager()
        self.analytics = analytics or AnalyticsEngine(self.db)
        self.config_path = config_path
        self.active_quarantines: Dict[str, Dict[str, Any]] = {}
        self.load_quarantines_from_db()

    @staticmethod
    def make_bucket_key(symbol: str, setup_type: str, session: str) -> str:
        return f"{str(symbol or 'UNKNOWN').upper()}::{str(setup_type or 'UNKNOWN').upper()}::{str(session or 'UNKNOWN').upper()}"

    def load_quarantines_from_db(self):
        """Loads persisted active bucket quarantines into memory on startup."""
        try:
            rows = self.db.get_hq_quarantines(active_only=True)
            self.active_quarantines = {r["bucket_key"]: r for r in rows}
        except Exception:
            self.active_quarantines = {}

    def is_bucket_quarantined(self, symbol: str, setup_type: str, session: str) -> Optional[str]:
        """Returns quarantine reason if this (symbol, setup, session) bucket is soft-paused."""
        if not getattr(cfg.learning, "hq_bucket_quarantine_enabled", True):
            return None
        key = self.make_bucket_key(symbol, setup_type, session)
        item = self.active_quarantines.get(key)
        if item and item.get("active", 1):
            return str(item.get("reason") or f"HQ bucket soft-quarantined: {key}")
        return None

    # -----------------------------------------------------------------------
    # 1. Per-Trade Forensic Post-Mortem (Normalized R-multiples)
    # -----------------------------------------------------------------------
    def record_trade_post_mortem(
        self,
        ticket: int,
        symbol: str,
        side: str,
        entry: float,
        sl: float,
        tp: float,
        exit_price: float,
        pnl: float,
        realized_r: float,
        setup_type: str = "UNKNOWN",
        session: str = "UNKNOWN",
        regime: str = "UNKNOWN",
        mae_price: float = 0.0,
        mfe_price: float = 0.0,
        atr_at_entry: float = 0.0,
        slippage_price: float = 0.0,
    ) -> Dict[str, Any]:
        """Analyzes and persists R-normalized forensic metrics for a settled trade."""
        risk_dist = abs(float(entry) - float(sl))
        mae_r = round(float(mae_price or 0.0) / risk_dist, 2) if risk_dist > 0 else 0.0
        mfe_r = round(float(mfe_price or 0.0) / risk_dist, 2) if risk_dist > 0 else 0.0
        sl_vs_atr = round(risk_dist / float(atr_at_entry), 2) if atr_at_entry and atr_at_entry > 0 else 0.0
        slippage_r = round(abs(float(slippage_price or 0.0)) / risk_dist, 2) if risk_dist > 0 else 0.0

        tags: List[str] = []
        if pnl > 0:
            if realized_r >= 1.8:
                verdict = "CLEAN_TP_EXPANSION"
                finding = f"Achieved +{realized_r:.2f}R target expansion cleanly (MAE {mae_r:.2f}R)."
            else:
                verdict = "SCALP_PROFIT_BANKED"
                finding = f"Banked +${pnl:.2f} ({realized_r:+.2f}R)."
        elif abs(pnl) <= 0.15:
            verdict = "BREAKEVEN_SHIELD"
            finding = "Exited near breakeven without full stop loss."
        else:
            if mfe_r >= 0.85:
                verdict = "REVERSED_AFTER_PROFIT"
                tags.append("MISSED_BE_PROTECTION")
                finding = f"Reached +{mfe_r:.2f}R before reversing to SL ({realized_r:+.2f}R)."
            elif sl_vs_atr > 0 and sl_vs_atr < 0.70:
                verdict = "SL_TOO_TIGHT_VS_ATR"
                tags.append("SL_TOO_TIGHT_VS_ATR")
                finding = f"SL distance ({risk_dist:.2f}) was only {sl_vs_atr:.2f}x ATR — stopped out by noise."
            elif str(regime).upper() == "CHOP":
                verdict = "CHOP_STOPOUT"
                tags.append("CHOP_REGIME")
                finding = f"Stopped out in CHOP regime (MFE {mfe_r:.2f}R)."
            else:
                verdict = "CLEAN_INVALIDATION"
                finding = f"Setup invalidated cleanly at {realized_r:+.2f}R (MFE {mfe_r:.2f}R)."

            if slippage_r >= 0.20:
                tags.append("HIGH_SLIPPAGE")

        pm = {
            "ticket": int(ticket),
            "symbol": symbol,
            "setup_type": setup_type,
            "session": session,
            "regime": regime,
            "side": side,
            "pnl": round(float(pnl), 2),
            "realized_r": round(float(realized_r), 2),
            "mae_r": mae_r,
            "mfe_r": mfe_r,
            "sl_vs_atr": sl_vs_atr,
            "verdict": verdict,
            "tags": tags,
            "finding": finding,
        }
        self.db.save_post_mortem(pm)
        return pm

    # -----------------------------------------------------------------------
    # 2. Granular Edge Matrix & Regime Breakdown
    # -----------------------------------------------------------------------
    def compute_edge_matrix(self, lookback_days: Optional[int] = None) -> Dict[str, Any]:
        """Builds (Symbol x Setup x Session) and Regime matrices over real settled trades."""
        days = lookback_days if lookback_days is not None else getattr(cfg.learning, "hq_lookback_days", 14)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%d %H:%M:%S")

        with self.db.get_connection() as conn:
            df = pd.read_sql_query(
                """
                SELECT ticket, symbol, setup_type, session, regime,
                       entry_price, stop_loss, profit, realized_r, mae, mfe, close_time
                FROM trades
                WHERE status IN ('CLOSED_TP', 'CLOSED_SL', 'CLOSED_MANUAL')
                  AND close_time IS NOT NULL
                  AND close_time >= ?
                """,
                conn,
                params=(cutoff,),
            )

        if df.empty:
            return {"lookback_days": days, "total_trades": 0, "buckets": [], "regimes": [], "top_winner": None, "top_bleeder": None}

        df = df.copy()
        df["setup_type"] = df["setup_type"].fillna("UNKNOWN")
        df["session"] = df["session"].fillna("UNKNOWN")
        df["regime"] = df["regime"].fillna("UNKNOWN")
        risk_dist = (df["entry_price"] - df["stop_loss"]).abs()
        safe_risk = risk_dist.where(risk_dist > 0.0, pd.NA)
        df["mae_r"] = (df["mae"].fillna(0.0) / safe_risk).fillna(0.0)
        df["mfe_r"] = (df["mfe"].fillna(0.0) / safe_risk).fillna(0.0)

        buckets: List[Dict[str, Any]] = []
        for (sym, setup, sess), grp in df.groupby(["symbol", "setup_type", "session"]):
            n = int(len(grp))
            wins = int((grp["profit"] > 0).sum())
            losses = int((grp["profit"] < 0).sum())
            gross_win = float(grp[grp["profit"] > 0]["profit"].sum())
            gross_loss = abs(float(grp[grp["profit"] < 0]["profit"].sum()))
            pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
            net_pnl = round(float(grp["profit"].sum()), 2)
            avg_r = round(float(grp["realized_r"].mean()), 2)
            buckets.append({
                "bucket_key": self.make_bucket_key(str(sym), str(setup), str(sess)),
                "symbol": str(sym),
                "setup_type": str(setup),
                "session": str(sess),
                "samples": n,
                "wins": wins,
                "losses": losses,
                "win_rate": round((wins / n) * 100.0, 1),
                "net_pnl": net_pnl,
                "profit_factor": pf,
                "avg_r": avg_r,
                "avg_mae_r": round(float(grp["mae_r"].mean()), 2),
                "avg_mfe_r": round(float(grp["mfe_r"].mean()), 2),
            })

        buckets.sort(key=lambda x: x["net_pnl"], reverse=True)

        regimes: List[Dict[str, Any]] = []
        for reg, grp in df.groupby("regime"):
            n = int(len(grp))
            wins = int((grp["profit"] > 0).sum())
            regimes.append({
                "regime": str(reg),
                "samples": n,
                "win_rate": round((wins / n) * 100.0, 1),
                "net_pnl": round(float(grp["profit"].sum()), 2),
                "avg_r": round(float(grp["realized_r"].mean()), 2),
            })
        regimes.sort(key=lambda x: x["net_pnl"], reverse=True)

        top_winner = buckets[0] if buckets and buckets[0]["net_pnl"] > 0 else None
        top_bleeder = buckets[-1] if buckets and buckets[-1]["net_pnl"] < 0 else None

        return {
            "lookback_days": days,
            "total_trades": int(len(df)),
            "buckets": buckets,
            "regimes": regimes,
            "top_winner": top_winner,
            "top_bleeder": top_bleeder,
        }

    # -----------------------------------------------------------------------
    # 3. Soft Bucket Auto-Quarantine (Sample-Guarded & Persistent)
    # -----------------------------------------------------------------------
    def refresh_bucket_quarantines(self, edge_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Evaluates (Symbol x Setup x Session) buckets and soft-quarantines proven bleeders."""
        matrix = edge_data or self.compute_edge_matrix()
        buckets = matrix.get("buckets", [])
        min_samples = int(getattr(cfg.learning, "hq_quarantine_min_samples", 15))
        max_pf = float(getattr(cfg.learning, "hq_quarantine_max_pf", 0.85))
        max_avg_r = float(getattr(cfg.learning, "hq_quarantine_max_avg_r", -0.15))

        # Group by symbol so we NEVER quarantine the last active bucket for any symbol
        by_symbol: Dict[str, List[Dict[str, Any]]] = {}
        for b in buckets:
            by_symbol.setdefault(b["symbol"], []).append(b)

        newly_quarantined: List[str] = []
        rehabilitated: List[str] = []

        for sym, sym_buckets in by_symbol.items():
            # Sort worst first, but protect at least the #1 best bucket per symbol
            sorted_best_first = sorted(sym_buckets, key=lambda x: (x["net_pnl"], x["profit_factor"]), reverse=True)
            protected_key = sorted_best_first[0]["bucket_key"] if sorted_best_first else None

            for b in sym_buckets:
                key = b["bucket_key"]
                setup = b["setup_type"].upper()
                if setup in PROTECTED_SETUPS or key == protected_key:
                    if key in self.active_quarantines:
                        b_rec = dict(b, active=False, reason="Protected top bucket for symbol")
                        self.db.upsert_hq_quarantine(b_rec)
                        self.active_quarantines.pop(key, None)
                        rehabilitated.append(key)
                    continue

                is_bleeder = (
                    b["samples"] >= min_samples
                    and b["profit_factor"] < max_pf
                    and b["avg_r"] < max_avg_r
                )
                is_recovered = b["avg_r"] >= 0.05 or b["profit_factor"] >= 1.05

                if is_bleeder:
                    reason = (
                        f"HQ Soft-Quarantine: {b['samples']} trades, WR {b['win_rate']}%, "
                        f"PF {b['profit_factor']}, AvgR {b['avg_r']:+.2f}R, PnL ${b['net_pnl']:+.2f}"
                    )
                    rec = dict(b, active=True, reason=reason)
                    self.db.upsert_hq_quarantine(rec)
                    if key not in self.active_quarantines:
                        newly_quarantined.append(key)
                    self.active_quarantines[key] = rec
                elif key in self.active_quarantines and is_recovered:
                    rec = dict(b, active=False, reason="Recovered positive expectancy")
                    self.db.upsert_hq_quarantine(rec)
                    self.active_quarantines.pop(key, None)
                    rehabilitated.append(key)

        return {
            "active_count": len(self.active_quarantines),
            "newly_quarantined": newly_quarantined,
            "rehabilitated": rehabilitated,
            "active_quarantines": list(self.active_quarantines.values()),
        }

    # -----------------------------------------------------------------------
    # 4. Replay-Verified Bounded Proposal Engine
    # -----------------------------------------------------------------------
    def _evaluate_replay_gate(self, param_path: str, proposed_val: Any, replay_df: Optional[pd.DataFrame]) -> Dict[str, Any]:
        """Runs ReplayEngine before/after candidate config change to verify zero regression."""
        if replay_df is None or replay_df.empty or len(replay_df) < 35:
            return {"ran": False, "passed": True, "note": "Insufficient candles for replay gate; empirical DB check only."}

        from app.testing.replay_engine import ReplayEngine
        baseline_res = ReplayEngine(initial_capital=1000.0).run_replay(replay_df)
        prev_val = _apply_cfg_in_memory(param_path, proposed_val)
        try:
            cand_res = ReplayEngine(initial_capital=1000.0).run_replay(replay_df)
        finally:
            _apply_cfg_in_memory(param_path, prev_val)

        base_pnl = float(baseline_res.get("net_pnl", 0.0))
        cand_pnl = float(cand_res.get("net_pnl", 0.0))
        base_dd = float(baseline_res.get("max_drawdown_pct", 0.0))
        cand_dd = float(cand_res.get("max_drawdown_pct", 0.0))
        passed = (cand_pnl >= base_pnl) and (cand_dd <= base_dd + 1.0)
        return {
            "ran": True,
            "passed": passed,
            "baseline_pnl": base_pnl,
            "candidate_pnl": cand_pnl,
            "baseline_dd_pct": base_dd,
            "candidate_dd_pct": cand_dd,
            "baseline_trades": int(baseline_res.get("total_trades", 0)),
            "candidate_trades": int(cand_res.get("total_trades", 0)),
        }

    def generate_proposals(
        self,
        day_utc: str,
        analytics_sugg: Dict[str, Any],
        replay_df: Optional[pd.DataFrame] = None,
    ) -> List[Dict[str, Any]]:
        """Generates bounded, deduplicated, replay-verified config tuning proposals."""
        if not analytics_sugg.get("ready"):
            return []

        existing_pending = self.db.get_hq_proposals(status="PENDING", limit=50)
        pending_keys = {(p["param_path"], str(p["proposed_value"])) for p in existing_pending}

        candidates: List[Tuple[str, Any, str]] = []

        # Rule 1: Loser reversal -> tighten BE trigger slightly within safe bounds
        avg_loser_mfe_r = float(analytics_sugg.get("avg_loser_mfe_r", 0.0))
        p75_loser_mfe_r = float(analytics_sugg.get("p75_loser_mfe_r", 0.0))
        if avg_loser_mfe_r >= 0.80 or p75_loser_mfe_r >= 1.05:
            p_path = "trade_manager.scalp.be_trigger_r"
            lo, hi, step = ALLOWED_TUNABLE_PARAMS[p_path]
            cur_val = float(_get_cfg_value(p_path))
            new_val = round(max(lo, cur_val - step), 2)
            if new_val < cur_val:
                candidates.append((
                    p_path,
                    new_val,
                    f"Losers hit {p75_loser_mfe_r:.2f}R p75 MFE before reversing. Move BE trigger {cur_val}R -> {new_val}R.",
                ))

        # Rule 2: Frequent tight-SL stopouts in recent post-mortems -> nudge ATR floor up
        recent_pms = self.db.get_recent_post_mortems(limit=30)
        sl_losses = [pm for pm in recent_pms if pm.get("pnl", 0.0) < 0]
        if len(sl_losses) >= 5:
            tight_cnt = sum(1 for pm in sl_losses if "SL_TOO_TIGHT_VS_ATR" in (pm.get("tags") or []))
            if (tight_cnt / len(sl_losses)) >= 0.30:
                p_path = "sl_tp.sl_structure_buffer_atr_min"
                lo, hi, step = ALLOWED_TUNABLE_PARAMS[p_path]
                cur_val = float(_get_cfg_value(p_path))
                new_val = round(min(hi, cur_val + step), 2)
                if new_val > cur_val:
                    candidates.append((
                        p_path,
                        new_val,
                        f"{tight_cnt}/{len(sl_losses)} recent SL hits had SL < 0.7x ATR. Raise min ATR buffer {cur_val} -> {new_val}.",
                    ))

        created: List[Dict[str, Any]] = []
        for param_path, proposed_val, reason in candidates:
            if (param_path, str(proposed_val)) in pending_keys:
                continue
            cur_val = _get_cfg_value(param_path)
            replay_res = self._evaluate_replay_gate(param_path, proposed_val, replay_df)
            if not replay_res.get("passed", True):
                continue

            prop_data = {
                "day_utc": day_utc,
                "param_path": param_path,
                "current_value": cur_val,
                "proposed_value": proposed_val,
                "reason": reason,
                "replay_summary": replay_res,
                "status": "PENDING",
            }
            pid = self.db.create_hq_proposal(prop_data)
            prop_data["id"] = pid
            created.append(prop_data)

        return created

    # -----------------------------------------------------------------------
    # 5. Config Apply & Rollback (Safe Backup + In-Memory Reload)
    # -----------------------------------------------------------------------
    def apply_proposal(self, proposal_id: Optional[int] = None) -> Dict[str, Any]:
        """Applies a PENDING proposal to config.yaml with timestamped backup and live cfg reload."""
        pending = self.db.get_hq_proposals(status="PENDING", limit=50)
        if not pending:
            return {"status": "noop", "message": "No pending HQ proposals to apply."}

        target = None
        if proposal_id is not None:
            for p in pending:
                if int(p["id"]) == int(proposal_id):
                    target = p
                    break
            if not target:
                return {"status": "error", "message": f"Pending proposal #{proposal_id} not found."}
        else:
            target = pending[0]

        param_path = target["param_path"]
        if param_path not in ALLOWED_TUNABLE_PARAMS:
            return {"status": "rejected", "message": f"Parameter '{param_path}' is outside safe HQ bounds."}

        lo, hi, _ = ALLOWED_TUNABLE_PARAMS[param_path]
        val = float(target["proposed_value"])
        if val < lo or val > hi:
            return {"status": "rejected", "message": f"Value {val} outside safe bounds [{lo}, {hi}]."}

        if not os.path.exists(self.config_path):
            return {"status": "error", "message": f"Config file not found at {self.config_path}"}

        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_path = os.path.join(BACKUP_DIR, f"config_backup_{stamp}_p{target['id']}.yaml")
        shutil.copy2(self.config_path, backup_path)

        with open(self.config_path, "r", encoding="utf-8") as f:
            raw_cfg = yaml.safe_load(f) or {}

        parts = param_path.split(".")
        cursor = raw_cfg
        for part in parts[:-1]:
            if part not in cursor or not isinstance(cursor[part], dict):
                cursor[part] = {}
            cursor = cursor[part]
        cursor[parts[-1]] = val

        with open(self.config_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(raw_cfg, f, sort_keys=False, allow_unicode=True)

        _apply_cfg_in_memory(param_path, val)

        with self.db.get_connection() as conn:
            settled_cnt = conn.execute(
                "SELECT COUNT(*) FROM trades WHERE status IN ('CLOSED_TP', 'CLOSED_SL', 'CLOSED_MANUAL')"
            ).fetchone()[0]

        self.db.update_hq_proposal_status(
            proposal_id=target["id"],
            status="APPLIED",
            config_backup_path=backup_path,
            baseline_trade_count=int(settled_cnt),
        )
        return {
            "status": "applied",
            "proposal_id": target["id"],
            "param_path": param_path,
            "previous_value": target["current_value"],
            "applied_value": val,
            "backup_path": backup_path,
        }

    def rollback_last_proposal(self) -> Dict[str, Any]:
        """Restores config.yaml from the latest APPLIED proposal backup and reloads cfg."""
        applied = self.db.get_hq_proposals(status="APPLIED", limit=10)
        if not applied:
            return {"status": "noop", "message": "No applied HQ proposals available to rollback."}

        target = applied[0]
        backup_path = target.get("config_backup_path")
        if not backup_path or not os.path.exists(backup_path):
            return {"status": "error", "message": f"Backup file missing for proposal #{target['id']}."}

        shutil.copy2(backup_path, self.config_path)
        fresh = load_config(self.config_path)
        # Update live singleton attributes in-place
        for section in ("sl_tp", "trade_manager", "learning", "daily_limits", "strategy"):
            if hasattr(fresh, section):
                setattr(cfg, section, getattr(fresh, section))

        self.db.update_hq_proposal_status(proposal_id=target["id"], status="ROLLED_BACK")
        return {
            "status": "rolled_back",
            "proposal_id": target["id"],
            "param_path": target["param_path"],
            "restored_from": backup_path,
        }

    def check_auto_rollback_guard(self) -> Optional[Dict[str, Any]]:
        """In auto_apply mode, automatically rolls back if next N settled trades have net negative PnL & AvgR < -0.15."""
        applied = self.db.get_hq_proposals(status="APPLIED", limit=1)
        if not applied:
            return None
        latest = applied[0]
        check_n = int(getattr(cfg.learning, "hq_rollback_check_trades", 20))
        baseline_cnt = int(latest.get("baseline_trade_count", 0))

        with self.db.get_connection() as conn:
            total_cnt = conn.execute(
                "SELECT COUNT(*) FROM trades WHERE status IN ('CLOSED_TP', 'CLOSED_SL', 'CLOSED_MANUAL')"
            ).fetchone()[0]
            if (total_cnt - baseline_cnt) < check_n:
                return None
            rows = conn.execute(
                """
                SELECT profit, realized_r FROM trades
                WHERE status IN ('CLOSED_TP', 'CLOSED_SL', 'CLOSED_MANUAL')
                ORDER BY close_time DESC LIMIT ?
                """,
                (check_n,),
            ).fetchall()

        if not rows:
            return None
        net_pnl = sum(float(r["profit"] or 0.0) for r in rows)
        avg_r = sum(float(r["realized_r"] or 0.0) for r in rows) / len(rows)
        if net_pnl < 0 and avg_r < -0.15:
            return self.rollback_last_proposal()
        return None

    # -----------------------------------------------------------------------
    # 6. Nightly HQ Orchestration & Report Formatter
    # -----------------------------------------------------------------------
    def run_nightly_audit(
        self,
        day_utc: Optional[str] = None,
        replay_df: Optional[pd.DataFrame] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Runs full nightly HQ learning loop and persists the structured report."""
        target_day = day_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if not force:
            existing = self.db.get_latest_hq_daily_report(day_utc=target_day)
            if existing:
                return existing

        daily_stats = self.analytics.compute_daily_performance(day_str=target_day)
        edge_data = self.compute_edge_matrix()
        q_res = self.refresh_bucket_quarantines(edge_data=edge_data)
        sugg = self.analytics.suggest_threshold_adjustments(min_sample=20)
        new_proposals = self.generate_proposals(day_utc=target_day, analytics_sugg=sugg, replay_df=replay_df)

        auto_applied: List[Dict[str, Any]] = []
        if getattr(cfg.learning, "hq_auto_apply", False) and new_proposals:
            for p in new_proposals:
                res = self.apply_proposal(proposal_id=p["id"])
                if res.get("status") == "applied":
                    auto_applied.append(res)

        rollback_res = self.check_auto_rollback_guard()

        report = {
            "day_utc": target_day,
            "total_trades": daily_stats["total_trades"],
            "win_rate": daily_stats["win_rate"],
            "net_pnl": daily_stats["net_profit"],
            "profit_factor": daily_stats["profit_factor"],
            "avg_r": daily_stats["avg_r"],
            "top_winner": edge_data.get("top_winner"),
            "top_bleeder": edge_data.get("top_bleeder"),
            "edge_matrix": edge_data.get("buckets", [])[:12],
            "recommendations": sugg.get("recommendations", []) if sugg.get("ready") else [sugg.get("message", "")],
            "quarantine_summary": q_res,
            "new_proposals": new_proposals,
            "auto_applied": auto_applied,
            "rollback": rollback_res,
        }
        report["summary_text"] = self.format_telegram_hq_brief(report)
        self.db.save_hq_daily_report(report)
        return report

    def format_telegram_hq_brief(self, report: Dict[str, Any]) -> str:
        """Formats concise Telegram HTML HQ Nightly Digest."""
        day = report.get("day_utc", "")
        pnl = float(report.get("net_pnl", 0.0))
        emoji = "🟢" if pnl >= 0 else "🔴"
        lines = [
            f"🏛️ <b>HQ NIGHTLY AUTO-LEARN BRIEF ({day})</b>",
            f"{emoji} <b>Today PnL:</b> ${pnl:+,.2f} | <b>Trades:</b> {report.get('total_trades', 0)} | <b>WR:</b> {report.get('win_rate', 0.0)}% | <b>PF:</b> {report.get('profit_factor', 0.0)}",
        ]
        tw = report.get("top_winner")
        if tw:
            lines.append(f"🏆 <b>Top Edge:</b> <code>{tw['symbol']} {tw['setup_type']} ({tw['session']})</code> ${tw['net_pnl']:+.2f} (PF {tw['profit_factor']})")
        tb = report.get("top_bleeder")
        if tb:
            lines.append(f"🩸 <b>#1 Bleeder:</b> <code>{tb['symbol']} {tb['setup_type']} ({tb['session']})</code> ${tb['net_pnl']:+.2f} (PF {tb['profit_factor']})")

        q_sum = report.get("quarantine_summary") or {}
        lines.append(f"🛡️ <b>Active Soft-Quarantines:</b> {q_sum.get('active_count', len(self.active_quarantines))}")

        recs = report.get("recommendations") or []
        if recs:
            lines.append("🧪 <b>HQ Insights:</b>\n• " + "\n• ".join(str(r) for r in recs[:3]))

        props = report.get("new_proposals") or self.db.get_hq_proposals(status="PENDING", limit=3)
        if props:
            lines.append("⚙️ <b>Pending Proposals (use /hq_apply):</b>")
            for p in props[:3]:
                lines.append(f"  #{p['id']} <code>{p['param_path']}</code>: {p['current_value']} → <b>{p['proposed_value']}</b>")
        return "\n".join(lines)
