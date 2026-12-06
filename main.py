"""
FastAPI Server for Disciplined XAUUSDm Scalping & Intraday Trading Engine.
"""

import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional

from app.core.orchestrator import MasterOrchestrator
from app.config import cfg


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    orchestrator.start_background_loop()
    yield
    orchestrator.is_running = False


app = FastAPI(title="Disciplined XAUUSDm Quant Trading Engine", version="4.0.0", lifespan=lifespan)
orchestrator = MasterOrchestrator()

FRONTEND_DIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend", "dist")
FRONTEND_ASSETS = os.path.join(FRONTEND_DIST, "assets")
if os.path.isdir(FRONTEND_ASSETS):
    app.mount("/assets", StaticFiles(directory=FRONTEND_ASSETS), name="assets")


@app.get("/ui")
def serve_warroom_ui():
    index_path = os.path.join(FRONTEND_DIST, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return JSONResponse({"error": "Frontend build not found at frontend/dist/index.html"}, status_code=404)


def fetch_chart_candles(symbol: str, interval: str, limit: int = 350):
    tf_map = {
        "1m": "M1",
        "5m": "M5",
        "15m": "M15",
        "1h": "H1",
        "4h": "H4",
        "1d": "D1"
    }
    tf = tf_map.get(interval.lower(), "M15")
    df = orchestrator.fetch_rates(tf, symbol=symbol, count=limit)
    candles = []
    
    if df is not None and not df.empty:
        for _, row in df.iterrows():
            t_val = int(row.get("time", row.get("timestamp", 0)))
            o = float(row.get("open", 0))
            h = float(row.get("high", 0))
            l = float(row.get("low", 0))
            c = float(row.get("close", 0))
            v = float(row.get("tick_volume", row.get("volume", 0)))
            if o > 0 and h > 0 and l > 0 and c > 0 and t_val > 0:
                candles.append({"time": t_val, "open": o, "high": h, "low": l, "close": c, "volume": v})
                
    # Fallback to Yahoo Finance when MT5 is closed or during weekend maintenance
    if len(candles) < 15:
        candles = []  # Clear to avoid mixing out-of-order timestamps
        yahoo_ticker_map = {
            "XAUUSDm": "GC=F",
            "BTCUSDm": "BTC-USD",
            "ETHUSDm": "ETH-USD",
            "DXY": "DX-Y.NYB"
        }
        ytick = yahoo_ticker_map.get(symbol, "GC=F" if "XAU" in symbol else ("BTC-USD" if "BTC" in symbol else "DX-Y.NYB"))
        y_int = "15m" if interval.lower() in ["15m", "15"] else ("5m" if interval.lower() in ["5m", "5"] else ("1m" if interval.lower() in ["1m", "1"] else "1h"))
        try:
            import urllib.request, json
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ytick}?interval={y_int}&range=5d"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                res_meta = data.get("chart", {}).get("result", [{}])[0]
                timestamps = res_meta.get("timestamp", [])
                quotes = res_meta.get("indicators", {}).get("quote", [{}])[0]
                opens = quotes.get("open", [])
                highs = quotes.get("high", [])
                lows = quotes.get("low", [])
                closes = quotes.get("close", [])
                volumes = quotes.get("volume", [])
                for i in range(len(timestamps)):
                    if opens[i] is not None and closes[i] is not None and timestamps[i] is not None:
                        candles.append({
                            "time": int(timestamps[i]),
                            "open": round(float(opens[i]), 2),
                            "high": round(float(highs[i]), 2),
                            "low": round(float(lows[i]), 2),
                            "close": round(float(closes[i]), 2),
                            "volume": float(volumes[i] or 100)
                        })
        except Exception:
            pass

    # Strictly deduplicate and sort by ascending timestamp
    seen_times = set()
    unique_candles = []
    for c in sorted(candles, key=lambda x: x["time"]):
        if c["time"] not in seen_times:
            seen_times.add(c["time"])
            unique_candles.append(c)

    return unique_candles


@app.get("/api/gold/chart")
def get_gold_chart(interval: str = "15m", limit: int = 350):
    candles = fetch_chart_candles("XAUUSDm", interval, limit)
    last_close = candles[-1]["close"] if candles else 2700.0
    setup_plan = {
        "side": "BUY",
        "planned_entry": round(last_close, 2),
        "planned_sl": round(last_close - 2.50, 2),
        "planned_tp": round(last_close + 5.00, 2),
        "asian_range": {
            "high": round(last_close + 1.80, 2),
            "low": round(last_close - 1.80, 2)
        }
    }
    return JSONResponse({
        "symbol": "XAUUSDm",
        "interval": interval,
        "candles": candles,
        "setup_plan": setup_plan
    })


@app.get("/api/dxy/chart")
def get_dxy_chart(interval: str = "15m", limit: int = 350):
    candles = fetch_chart_candles("DXY", interval, limit)
    return JSONResponse({
        "symbol": "DXY",
        "interval": interval,
        "candles": candles
    })


@app.get("/api/btc/chart")
def get_btc_chart(interval: str = "15m", limit: int = 350):
    candles = fetch_chart_candles("BTCUSDm", interval, limit)
    last_close = candles[-1]["close"] if candles else 59400.0
    setup_plan = {
        "side": "BUY",
        "planned_entry": round(last_close, 2),
        "planned_sl": round(last_close - 120.0, 2),
        "planned_tp": round(last_close + 240.0, 2)
    }
    return JSONResponse({
        "symbol": "BTCUSDm",
        "interval": interval,
        "candles": candles,
        "setup_plan": setup_plan
    })


@app.get("/")
def root():
    return {
        "engine": "Disciplined XAUUSDm Trading Engine",
        "symbol": cfg.symbol,
        "mode": cfg.mode,
        "status": "PAUSED" if orchestrator.is_paused else "ACTIVE",
        "mt5_connected": orchestrator.exness.connected
    }


@app.get("/api/status")
def get_status():
    orchestrator.exness.refresh_balance()
    # Serialize managed trades safely (converting datetime objects to string)
    serialized_trades = []
    for t in orchestrator.trade_manager.managed_trades.values():
        t_copy = dict(t)
        for k, v in t_copy.items():
            if hasattr(v, "isoformat"):
                t_copy[k] = v.isoformat()
        serialized_trades.append(t_copy)

    return JSONResponse({
        "status": "PAUSED" if orchestrator.is_paused else "ACTIVE",
        "symbol": cfg.symbol,
        "mt5": {
            "connected": orchestrator.exness.connected,
            "account_id": orchestrator.exness.account_id,
            "balance": orchestrator.exness.balance,
            "equity": orchestrator.exness.equity,
            "floating_pnl": orchestrator.exness.floating_pnl,
            "open_positions": orchestrator.exness.open_positions
        },
        "daily_limits": {
            "trade_count": orchestrator.shield.daily_trade_count,
            "max_trades": cfg.daily_limits.max_trades_per_day,
            "realized_pnl": orchestrator.shield.daily_realized_pnl,
            "consecutive_losses": orchestrator.shield.consecutive_losses,
            "day_stopped": orchestrator.shield.day_stopped
        },
        "managed_trades": serialized_trades
    })


@app.get("/api/telemetry")
def get_telemetry():
    orchestrator.exness.refresh_balance()
    return JSONResponse({
        "status": "PAUSED" if orchestrator.is_paused else "ACTIVE",
        "symbol": cfg.symbol,
        "balance": orchestrator.exness.balance,
        "equity": orchestrator.exness.equity,
        "open_positions": orchestrator.exness.open_positions,
        "exness": {
            "connected": orchestrator.exness.connected,
            "balance": orchestrator.exness.balance,
            "equity": orchestrator.exness.equity,
            "floating_pnl": orchestrator.exness.floating_pnl,
            "open_positions": orchestrator.exness.open_positions,
        },
        "gen3": {
            "is_running": orchestrator.is_running,
            "is_paused": orchestrator.is_paused,
        },
        "system_logs": orchestrator.system_logs[:20],
        "daily_trade_count": orchestrator.shield.daily_trade_count,
        "daily_pnl": orchestrator.shield.daily_realized_pnl,
        "avg_spread": orchestrator.shield.get_rolling_avg_spread(symbol=cfg.symbol),
        "quarantined_setups": orchestrator.evolver.quarantined_setups,
        "hq_quarantines_count": len(orchestrator.hq_learner.active_quarantines),
        "hq_pending_proposals": len(orchestrator.db.get_hq_proposals(status="PENDING", limit=20)),
        "news_events_count": len(orchestrator.news.events),
    })


@app.post("/api/trade/close/{ticket}")
def close_single_trade(ticket: int):
    return JSONResponse(orchestrator.exness.close_position(ticket))


@app.post("/api/trade/panic_flat")
def panic_flat():
    return JSONResponse(orchestrator.exness.close_all_positions())


@app.post("/api/backtest")
def run_replay_backtest(symbol: str = "XAUUSDm", timeframe: str = "M5", bars: int = 200):
    from app.testing.replay_engine import ReplayEngine
    df = orchestrator.fetch_rates(timeframe, count=bars, symbol=symbol)
    if df.empty or len(df) < 30:
        return JSONResponse({"status": "error", "message": f"Insufficient {symbol} {timeframe} candles"}, status_code=400)
    engine = ReplayEngine()
    res = engine.run_replay(df, symbol=symbol)
    return JSONResponse({"status": "success", "symbol": symbol, "timeframe": timeframe, "results": res})


@app.post("/api/pause")
def pause_trading():
    orchestrator.is_paused = True
    return JSONResponse({"status": "paused"})


@app.post("/api/resume")
def resume_trading():
    orchestrator.is_paused = False
    if hasattr(orchestrator, "risk_manager"):
        orchestrator.risk_manager.kill_switch_triggered = False
        orchestrator.risk_manager.trading_halted_reason = ""
    return JSONResponse({"status": "resumed"})


@app.post("/api/closeall")
def close_all():
    res = orchestrator.exness.close_all_positions()
    return JSONResponse(res)


@app.get("/api/report")
def get_report():
    stats = orchestrator.analytics.compute_daily_performance()
    return JSONResponse(stats)


@app.get("/api/suggest")
def get_suggestions():
    sugg = orchestrator.analytics.suggest_threshold_adjustments()
    return JSONResponse(sugg)


@app.get("/api/hq/status")
def get_hq_status():
    """Returns HQ Auto-Learner edge matrix, active quarantines, proposals, and latest report."""
    edge_data = orchestrator.hq_learner.compute_edge_matrix()
    latest_report = orchestrator.db.get_latest_hq_daily_report()
    quarantines = orchestrator.db.get_hq_quarantines(active_only=True)
    pending = orchestrator.db.get_hq_proposals(status="PENDING", limit=20)
    applied = orchestrator.db.get_hq_proposals(status="APPLIED", limit=10)
    post_mortems = orchestrator.db.get_recent_post_mortems(limit=15)
    return JSONResponse({
        "hq_learner_enabled": getattr(cfg.learning, "hq_learner_enabled", True),
        "hq_auto_apply": getattr(cfg.learning, "hq_auto_apply", False),
        "bucket_quarantine_enabled": getattr(cfg.learning, "hq_bucket_quarantine_enabled", True),
        "edge_matrix": edge_data,
        "latest_report": latest_report,
        "active_quarantines": quarantines,
        "pending_proposals": pending,
        "applied_proposals": applied,
        "recent_post_mortems": post_mortems,
    })


@app.post("/api/hq/run")
def run_hq_audit():
    """Runs HQ Auto-Learner nightly audit & proposal generation immediately."""
    replay_df = orchestrator.fetch_rates("M5", count=150, symbol=cfg.symbol)
    report = orchestrator.hq_learner.run_nightly_audit(replay_df=replay_df, force=True)
    return JSONResponse({"status": "success", "report": report})


@app.post("/api/hq/apply")
def apply_hq_proposal(proposal_id: Optional[int] = None):
    """Applies a replay-verified pending HQ proposal safely with config backup."""
    res = orchestrator.hq_learner.apply_proposal(proposal_id=proposal_id)
    code = 200 if res.get("status") in ("applied", "noop") else 400
    return JSONResponse(res, status_code=code)


@app.post("/api/hq/rollback")
def rollback_hq_proposal():
    """Rolls back the most recently applied HQ config change."""
    res = orchestrator.hq_learner.rollback_last_proposal()
    code = 200 if res.get("status") in ("rolled_back", "noop") else 400
    return JSONResponse(res, status_code=code)


@app.post("/api/cycle")
def manual_cycle():
    orchestrator.run_cycle()
    return JSONResponse({"status": "cycle_completed"})


@app.get("/api/export_csv")
def export_csv():
    res = orchestrator.db.export_journal_csv()
    return JSONResponse(res)


@app.post("/api/restart")
def restart_engine():
    import threading
    def _kill():
        import time
        time.sleep(1)
        os._exit(0)
    threading.Thread(target=_kill).start()
    return JSONResponse({"status": "restarting"})


@app.get("/api/orderflow/footprint")
def get_orderflow_footprint(symbol: str = "XAUUSDm", timeframe: str = "M5", bars: int = 12):
    df = orchestrator.fetch_rates(timeframe, count=max(bars + 15, 30), symbol=symbol)
    if df is None or df.empty:
        # Seamless fallback to chart candles so footprint is always 100% available
        fallback_candles = fetch_chart_candles(symbol, timeframe.lower(), limit=max(bars + 15, 40))
        if fallback_candles:
            df = pd.DataFrame(fallback_candles)
            
    if df is None or df.empty:
        return JSONResponse({"status": "error", "message": f"No data for {symbol} {timeframe}"}, status_code=400)
    
    tick_step = 0.50 if "XAU" in symbol.upper() else (10.0 if "BTC" in symbol.upper() else 1.0)
    footprint_bars = orchestrator.strategy.orderflow.generate_footprint_bars(df, tick_size=tick_step, num_bars=bars)
    of_summary = orchestrator.strategy.orderflow.analyze_orderflow(df)
    
    return JSONResponse({
        "status": "success",
        "symbol": symbol,
        "timeframe": timeframe,
        "bars_count": len(footprint_bars),
        "summary": {
            "bias": of_summary.get("bias"),
            "delta": of_summary.get("delta"),
            "cvd": of_summary.get("cvd"),
            "absorption": of_summary.get("absorption"),
            "imbalance": of_summary.get("imbalance"),
            "confluences": of_summary.get("confluences")
        },
        "footprint_bars": footprint_bars
    })


@app.post("/api/client_log")
async def log_client_error(request: Request):
    try:
        payload = await request.json()
        logger.error(f"[BROWSER_CLIENT_ERROR] {payload}")
        with open("client_errors.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now(timezone.utc).isoformat()} - {json.dumps(payload)}\n")
        return JSONResponse({"status": "logged"})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/api/scan_debug")
def scan_debug():
    results = {}
    symbols = ["XAUUSDm", "BTCUSDm", "ETHUSDm"]
    for sym in symbols:
        df_m1 = orchestrator.fetch_rates("M1", count=60, symbol=sym)
        df_m5 = orchestrator.fetch_rates("M5", count=60, symbol=sym)
        df_m15 = orchestrator.fetch_rates("M15", count=60, symbol=sym)
        df_h1 = orchestrator.fetch_rates("H1", count=60, symbol=sym)

        curr_spread = 0.20 if "XAU" in sym else (20.0 if "BTC" in sym else 2.0)
        try:
            import MetaTrader5 as mt5
            t_now = mt5.symbol_info_tick(sym)
            if t_now:
                curr_spread = round(t_now.ask - t_now.bid, 2)
        except Exception:
            pass

        sh_res = orchestrator.shield.evaluate_shield(
            current_equity=orchestrator.exness.equity or 90.0,
            current_spread=curr_spread,
            open_positions=orchestrator.exness.open_positions,
            symbol=sym,
            proposed_trade_style="scalp"
        )

        reg_res = orchestrator.regime.classify_regime(df_m15)
        m1_cand = orchestrator.strategy.check_m1_fast_scalp(df_m1, atr_14=2.0)
        cands = orchestrator.strategy.scan_opportunities(df_h1, df_m15, df_m5, df_m1=df_m1, style="scalp", regime_data=reg_res)

        results[sym] = {
            "candle_counts": {"m1": len(df_m1), "m5": len(df_m5), "m15": len(df_m15), "h1": len(df_h1)},
            "spread": curr_spread,
            "shield": sh_res,
            "regime": reg_res.get("regime"),
            "m1_fast_scalp": m1_cand,
            "candidates_count": len(cands),
            "candidates": cands
        }
    return JSONResponse(results)
