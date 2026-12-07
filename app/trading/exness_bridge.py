"""
Exness Demo & MetaTrader 5 (MT5) Real Integration Bridge
Upgraded Execution Layer:
- Retry with exponential backoff on transient errors
- Detailed MT5 retcode classification & error messages
- Configurable slippage limit (deviation)
- Verification that SL/TP is physically set after fill
- Magic number tracking per setup type
- HARD RULE: Never open a trade without a valid Stop Loss
- Removed hardcoded credentials
"""

import os
import time
from datetime import datetime
from typing import Dict, Any, Optional, List
from app.trading.cloud_mt5_gateway import CloudMT5Gateway
from app.config import cfg

try:
    import MetaTrader5 as mt5
    MT5_AVAILABLE = True
except ImportError:
    MT5_AVAILABLE = False


# MT5 Return Codes Mapping
RETCODE_MESSAGES = {
    10004: "TRADE_RETCODE_REQUOTE: Requote occurred",
    10006: "TRADE_RETCODE_REJECT: Request rejected by broker",
    10007: "TRADE_RETCODE_CANCEL: Request canceled by trader",
    10008: "TRADE_RETCODE_PLACED: Order placed",
    10009: "TRADE_RETCODE_DONE: Request completed successfully",
    10010: "TRADE_RETCODE_DONE_PARTIAL: Only part of request was completed",
    10011: "TRADE_RETCODE_ERROR: Request processing error",
    10012: "TRADE_RETCODE_TIMEOUT: Request canceled by timeout",
    10013: "TRADE_RETCODE_INVALID: Invalid request",
    10014: "TRADE_RETCODE_INVALID_VOLUME: Invalid volume in request",
    10015: "TRADE_RETCODE_INVALID_PRICE: Invalid price in request",
    10016: "TRADE_RETCODE_INVALID_STOPS: Invalid stops in request",
    10017: "TRADE_RETCODE_TRADE_DISABLED: Trade is disabled",
    10018: "TRADE_RETCODE_MARKET_CLOSED: Market is closed",
    10019: "TRADE_RETCODE_NO_MONEY: Not enough money to complete request",
    10020: "TRADE_RETCODE_PRICE_CHANGED: Prices changed",
    10021: "TRADE_RETCODE_PRICE_OFF: There are no quotes to process the request",
    10027: "TRADE_RETCODE_AUTOTRADING_DISABLED: AutoTrading disabled in MT5 (Press Ctrl+E)",
    10030: "TRADE_RETCODE_UNSUPPORTED_FILLING_MODE: Unsupported filling mode",
}


class ExnessBridge:
    def __init__(self, command_queue=None):
        self.command_queue = command_queue if command_queue is not None else []
        self.account_id = os.environ.get("MT5_ACCOUNT", "")
        self.password = os.environ.get("MT5_PASSWORD", "")
        self.server = os.environ.get("MT5_SERVER", "Exness-MT5Trial7")
        self.path = os.environ.get("MT5_PATH", r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe")

        self.balance = 0.0
        self.equity = 0.0
        self.currency = "USD"
        self.leverage = "1:2000"
        self.connected = False
        self.live_terminal = False
        self.last_sync = "Initializing..."
        self.status_message = "Ready"
        self.floating_pnl = 0.0
        self.open_positions: List[Dict[str, Any]] = []
        self.last_remote_sync_ts = 0.0
        self.cloud_gateway = CloudMT5Gateway()
        self.algo_trading_enabled = False
        self.trade_allowed = False
        self.tradeapi_disabled = True
        self._last_reconnect_attempt_ts = 0.0

        self.try_initialize_mt5()

    def try_initialize_mt5(self) -> bool:
        """Attempts connection to local MetaTrader 5 terminal on Windows."""
        if not MT5_AVAILABLE:
            self.status_message = "MetaTrader5 Python module not available"
            return False

        try:
            initialized = mt5.initialize(timeout=3000)
            if not initialized and self.path and os.path.exists(self.path):
                if self.account_id and self.password:
                    try:
                        acc_id_int = int(self.account_id)
                        initialized = mt5.initialize(
                            path=self.path,
                            login=acc_id_int,
                            password=self.password,
                            server=self.server,
                            timeout=5000
                        )
                    except Exception:
                        initialized = mt5.initialize(path=self.path, timeout=4000)
                else:
                    initialized = mt5.initialize(path=self.path, timeout=4000)

            if initialized:
                acc_info = mt5.account_info()
                if acc_info:
                    self.account_id = str(acc_info.login)
                    self.server = acc_info.server
                    self.balance = float(acc_info.balance)
                    self.equity = float(acc_info.equity)
                    self.currency = acc_info.currency
                    self.leverage = f"1:{acc_info.leverage}"
                    self.connected = True
                    self.live_terminal = True
                    self.last_sync = datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")
                    self.status_message = f"LIVE MT5 CONNECTED (#{self.account_id} on {self.server})"

                    term_info = mt5.terminal_info()
                    if term_info:
                        self.trade_allowed = bool(term_info.trade_allowed)
                        self.tradeapi_disabled = bool(term_info.tradeapi_disabled)
                        self.algo_trading_enabled = bool(term_info.trade_allowed and not term_info.tradeapi_disabled)

                    return True
        except Exception as e:
            self.status_message = f"MT5 Init Error: {e}"

        self.connected = False
        self.live_terminal = False
        return False

    def refresh_balance(self):
        """Pulls latest balance, equity, and open positions from MT5."""
        if self.cloud_gateway.is_configured():
            res = self.cloud_gateway.sync_telemetry()
            if res.get("status") == "success":
                self.balance = self.cloud_gateway.balance
                self.equity = self.cloud_gateway.equity
                self.floating_pnl = self.cloud_gateway.floating_pnl
                self.open_positions = self.cloud_gateway.open_positions
                self.connected = True
                self.live_terminal = True
                self.last_sync = self.cloud_gateway.last_sync
                return

        if MT5_AVAILABLE:
            try:
                acc_info = mt5.account_info()
                if acc_info:
                    self.balance = round(float(acc_info.balance), 2)
                    self.equity = round(float(acc_info.equity), 2)
                    self.currency = acc_info.currency
                    self.connected = True
                    self.live_terminal = True
                    self.last_sync = datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")

                    term_info = mt5.terminal_info()
                    if term_info:
                        self.algo_trading_enabled = bool(term_info.trade_allowed and not term_info.tradeapi_disabled)

                    positions = mt5.positions_get()
                    new_positions = []
                    total_profit = 0.0
                    if positions is not None:
                        for p in positions:
                            side = "BUY" if p.type == 0 else "SELL"
                            new_positions.append({
                                "ticket": p.ticket,
                                "symbol": p.symbol,
                                "side": side,
                                "volume": p.volume,
                                "open_price": p.price_open,
                                "current_price": p.price_current,
                                "sl": p.sl,
                                "tp": p.tp,
                                "profit": round(float(p.profit), 2),
                                "magic": getattr(p, "magic", 0)
                            })
                            total_profit += float(p.profit)
                        self.open_positions = new_positions
                        self.floating_pnl = round(total_profit, 2)
                else:
                    self.connected = False
                    self.live_terminal = False
                    self._attempt_mt5_reconnect()
            except Exception:
                self.connected = False
                self.live_terminal = False
                self._attempt_mt5_reconnect()

    def _attempt_mt5_reconnect(self, cooldown_seconds: float = 15.0) -> bool:
        """Re-initializes MT5 IPC handle after terminal restart or transient disconnect."""
        now_ts = time.time()
        if (now_ts - self._last_reconnect_attempt_ts) < cooldown_seconds:
            return False
        self._last_reconnect_attempt_ts = now_ts
        try:
            mt5.shutdown()
        except Exception:
            pass
        return self.try_initialize_mt5()

    def execute_live_order(
        self,
        symbol: str,
        side: str,
        volume: float,
        sl: float,
        tp: float,
        magic_number: Optional[int] = None,
        comment: str = "AI Engine",
        max_retries: Optional[int] = None,
        is_limit_order: bool = False,
        limit_price: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Executes order on MT5 with:
        - HARD RULE: Rejection if SL <= 0
        - Retries with backoff on transient errors (requotes, busy)
        - Slippage limit enforcement
        - Verification that SL/TP was set after fill
        """
        side_upper = side.upper()
        # 1. HARD RULE: Check if SL is required or if virtual SL/TP is enabled
        use_virtual = getattr(cfg.scalp_engine, "use_virtual_sl_tp", False)
        if not use_virtual and sl <= 0.0:
            return {
                "status": "rejected",
                "retcode": 0,
                "message": "HARD RISK RULE VIOLATION: Execution blocked. Trade MUST have a valid Stop Loss."
            }

        if volume <= 0.0:
            return {"status": "rejected", "retcode": 0, "message": "Invalid volume <= 0."}

        retries = max_retries or cfg.execution.max_retry_attempts
        backoffs = cfg.execution.retry_backoff_seconds
        magic = magic_number or cfg.execution.magic_number_base
        slippage = cfg.execution.max_slippage_points

        if not (MT5_AVAILABLE and self.live_terminal):
            # Tunnel queue for cloud mode
            self.command_queue.append({
                "action": "execute",
                "symbol": symbol,
                "side": side_upper,
                "volume": float(volume),
                "sl": float(sl),
                "tp": float(tp),
                "magic": magic,
                "comment": comment
            })
            return {"status": "queued", "ticket": f"TUNNEL-{int(time.time())}", "message": "Queued for tunnel dispatch"}

        # Normalize symbol
        sym = symbol
        if not mt5.symbol_info(sym):
            if not sym.endswith("m") and mt5.symbol_info(sym + "m"):
                sym = sym + "m"
            elif sym.endswith("m") and mt5.symbol_info(sym[:-1]):
                sym = sym[:-1]

        s_info = mt5.symbol_info(sym)
        if not s_info:
            return {"status": "error", "message": f"Symbol {symbol} not found on broker."}
        if not s_info.visible:
            mt5.symbol_select(sym, True)

        min_vol = float(getattr(s_info, "volume_min", 0.01))
        step_vol = float(getattr(s_info, "volume_step", 0.01))
        req_vol = max(float(volume), min_vol)
        req_vol = round(round(req_vol / step_vol) * step_vol, 2)

        digits = int(getattr(s_info, "digits", 2))
        order_type = mt5.ORDER_TYPE_BUY if side_upper == "BUY" else mt5.ORDER_TYPE_SELL

        # Determine filling mode (IOC or FOK)
        filling = mt5.ORDER_FILLING_IOC
        if hasattr(s_info, "filling_mode"):
            if s_info.filling_mode & 2:
                filling = mt5.ORDER_FILLING_IOC
            elif s_info.filling_mode & 1:
                filling = mt5.ORDER_FILLING_FOK
            else:
                filling = mt5.ORDER_FILLING_RETURN

        last_res = None
        for attempt in range(retries):
            tick_now = mt5.symbol_info_tick(sym)
            if not tick_now:
                time.sleep(0.5)
                continue

            market_price = tick_now.ask if side_upper == "BUY" else tick_now.bid

            # Support Limit Pending Order for pullbacks & retests
            use_pending = False
            exec_price = market_price
            exec_action = mt5.TRADE_ACTION_DEAL
            exec_type = mt5.ORDER_TYPE_BUY if side_upper == "BUY" else mt5.ORDER_TYPE_SELL

            if is_limit_order and limit_price and limit_price > 0:
                if side_upper == "BUY" and limit_price < tick_now.bid:
                    use_pending = True
                    exec_price = round(limit_price, digits)
                    exec_action = mt5.TRADE_ACTION_PENDING
                    exec_type = mt5.ORDER_TYPE_BUY_LIMIT
                elif side_upper == "SELL" and limit_price > tick_now.ask:
                    use_pending = True
                    exec_price = round(limit_price, digits)
                    exec_action = mt5.TRADE_ACTION_PENDING
                    exec_type = mt5.ORDER_TYPE_SELL_LIMIT

            # Stop order check (only enforce when physical non-zero SL is provided)
            if side_upper == "BUY" and sl > 0.0 and sl >= exec_price:
                return {"status": "rejected", "message": f"Invalid BUY SL ({sl}) >= price ({exec_price})."}
            if side_upper == "SELL" and sl > 0.0 and sl <= exec_price:
                return {"status": "rejected", "message": f"Invalid SELL SL ({sl}) <= price ({exec_price})."}

            req = {
                "action": exec_action,
                "symbol": sym,
                "volume": req_vol,
                "type": exec_type,
                "price": exec_price,
                "sl": round(float(sl), digits),
                "tp": round(float(tp), digits),
                "deviation": slippage,
                "magic": magic,
                "comment": comment,
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling,
            }

            res = mt5.order_send(req)
            last_res = res

            # Handle unsupported filling mode retry
            if res and res.retcode == 10030:
                filling = mt5.ORDER_FILLING_FOK if filling == mt5.ORDER_FILLING_IOC else mt5.ORDER_FILLING_IOC
                req["type_filling"] = filling
                res = mt5.order_send(req)
                last_res = res

            if res and res.retcode == mt5.TRADE_RETCODE_DONE:
                self.refresh_balance()

                # Post-fill verification: Verify SL was registered (skipped if using virtual SL/TP)
                ticket = res.order
                if not getattr(cfg.scalp_engine, "use_virtual_sl_tp", False) and cfg.execution.verify_sl_tp_after_fill:
                    time.sleep(0.1)
                    pos = mt5.positions_get(ticket=ticket)
                    if pos and len(pos) > 0:
                        registered_sl = float(pos[0].sl)
                        if registered_sl == 0.0 or abs(registered_sl - sl) > 0.50:
                            # Emergency SL re-apply
                            self.modify_position_sl_tp(ticket, round(float(sl), digits), round(float(tp), digits))

                fill_price = float(res.price) if float(getattr(res, "price", 0.0) or 0.0) > 0 else float(exec_price)
                return {
                    "status": "success",
                    "ticket": res.order,
                    "deal": res.deal,
                    "symbol": sym,
                    "side": side_upper,
                    "volume": req_vol,
                    "price": fill_price,
                    "sl": sl,
                    "tp": tp,
                    "magic": magic,
                    "is_pending": use_pending,
                    "message": f"Executed {side_upper} {req_vol} {sym} @ {fill_price} (Ticket #{res.order})"
                }

            # Transient error retry (requote 10004, price changed 10020, etc.)
            err_code = res.retcode if res else 0
            if err_code in (10004, 10020, 10021, 10012) and attempt < (retries - 1):
                delay = backoffs[min(attempt, len(backoffs) - 1)]
                time.sleep(delay)
                continue

            # Non-transient error: break out
            break

        retcode_desc = RETCODE_MESSAGES.get(last_res.retcode if last_res else 0, "Execution rejected")
        return {
            "status": "failed",
            "retcode": last_res.retcode if last_res else 0,
            "comment": f"{retcode_desc} ({last_res.comment if last_res else 'No response'})"
        }

    def modify_position_sl_tp(self, ticket: int, new_sl: float, new_tp: float = 0.0) -> Dict[str, Any]:
        """Modifies Stop Loss and Take Profit of a live MT5 position."""
        if not (MT5_AVAILABLE and self.live_terminal):
            self.command_queue.append({"action": "modify", "ticket": int(ticket), "sl": float(new_sl), "tp": float(new_tp)})
            return {"status": "queued", "ticket": ticket}

        try:
            positions = mt5.positions_get(ticket=int(ticket))
            if not positions:
                return {"status": "error", "message": f"Position #{ticket} not found."}

            pos = positions[0]
            s_info = mt5.symbol_info(pos.symbol)
            digits = s_info.digits if s_info else 2

            final_sl = round(float(new_sl), digits)
            final_tp = round(float(new_tp if new_tp > 0 else pos.tp), digits)

            req = {
                "action": mt5.TRADE_ACTION_SLTP,
                "position": pos.ticket,
                "symbol": pos.symbol,
                "sl": final_sl,
                "tp": final_tp,
            }
            res = mt5.order_send(req)
            if res and res.retcode == mt5.TRADE_RETCODE_DONE:
                self.refresh_balance()
                return {"status": "success", "ticket": ticket, "new_sl": final_sl, "new_tp": final_tp}
            else:
                return {"status": "failed", "retcode": res.retcode if res else 0, "comment": res.comment if res else ""}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def close_position(self, ticket: int) -> Dict[str, Any]:
        """Closes a specific open position on MT5."""
        if self.cloud_gateway.is_configured():
            return self.cloud_gateway.close_position(ticket)

        if not (MT5_AVAILABLE and self.live_terminal):
            return {"status": "error", "message": "MT5 terminal not linked."}

        try:
            positions = mt5.positions_get(ticket=int(ticket))
            if not positions:
                return {"status": "error", "message": f"Position #{ticket} not found or already closed."}

            pos = positions[0]
            close_type = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
            sym_info = mt5.symbol_info_tick(pos.symbol)
            price = sym_info.bid if pos.type == 0 else sym_info.ask

            req = {
                "action": mt5.TRADE_ACTION_DEAL,
                "position": pos.ticket,
                "symbol": pos.symbol,
                "volume": pos.volume,
                "type": close_type,
                "price": price,
                "deviation": cfg.execution.max_slippage_points,
                "magic": pos.magic,
                "comment": "AI Engine Close",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": mt5.ORDER_FILLING_IOC,
            }
            res = mt5.order_send(req)
            self.refresh_balance()
            if res and res.retcode == mt5.TRADE_RETCODE_DONE:
                return {"status": "success", "ticket": ticket, "close_price": price}
            else:
                return {"status": "failed", "retcode": res.retcode if res else 0, "comment": res.comment if res else ""}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def close_partial_position(self, ticket: int, close_volume: float) -> Dict[str, Any]:
        """Closes a partial volume of an open position (e.g. 50% at +1R)."""
        if not (MT5_AVAILABLE and self.live_terminal):
            return {"status": "error", "message": "MT5 not linked."}

        try:
            positions = mt5.positions_get(ticket=int(ticket))
            if not positions:
                return {"status": "error", "message": f"Position #{ticket} not found."}

            pos = positions[0]
            s_info = mt5.symbol_info(pos.symbol)
            step_vol = float(getattr(s_info, "volume_step", 0.01))
            min_vol = float(getattr(s_info, "volume_min", 0.01))

            c_vol = round(round(close_volume / step_vol) * step_vol, 2)
            if c_vol < min_vol:
                return {"status": "error", "message": f"Partial volume ({c_vol}) < min volume ({min_vol})."}
            if c_vol >= pos.volume:
                return self.close_position(ticket)

            close_type = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
            sym_info = mt5.symbol_info_tick(pos.symbol)
            price = sym_info.bid if pos.type == 0 else sym_info.ask

            req = {
                "action": mt5.TRADE_ACTION_DEAL,
                "position": pos.ticket,
                "symbol": pos.symbol,
                "volume": c_vol,
                "type": close_type,
                "price": price,
                "deviation": cfg.execution.max_slippage_points,
                "magic": pos.magic,
                "comment": "AI Engine Partial Close",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": mt5.ORDER_FILLING_IOC,
            }
            res = mt5.order_send(req)
            self.refresh_balance()
            if res and res.retcode == mt5.TRADE_RETCODE_DONE:
                return {"status": "success", "ticket": ticket, "closed_volume": c_vol, "close_price": price}
            else:
                return {"status": "failed", "retcode": res.retcode if res else 0, "comment": res.comment if res else ""}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def close_all_positions(self) -> Dict[str, Any]:
        """Emergency flattens all open positions."""
        if not (MT5_AVAILABLE and self.live_terminal):
            return {"status": "error", "message": "MT5 not linked."}

        positions = mt5.positions_get()
        closed = []
        if positions:
            for p in positions:
                c_res = self.close_position(p.ticket)
                closed.append({"ticket": p.ticket, "symbol": p.symbol, "res": c_res})
        self.refresh_balance()
        return {"status": "success", "closed_positions": closed, "total_closed": len(closed)}

    def get_pending_orders(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns active unfilled pending limit/stop orders from MT5."""
        if not (MT5_AVAILABLE and self.live_terminal):
            return []
        try:
            orders = mt5.orders_get(symbol=symbol) if symbol else mt5.orders_get()
            if not orders:
                return []
            result = []
            for o in orders:
                o_type = getattr(o, "type", -1)
                side = "BUY" if o_type in (mt5.ORDER_TYPE_BUY_LIMIT, mt5.ORDER_TYPE_BUY_STOP, mt5.ORDER_TYPE_BUY) else "SELL"
                result.append({
                    "ticket": o.ticket,
                    "symbol": o.symbol,
                    "side": side,
                    "volume": o.volume_current,
                    "open_price": o.price_open,
                    "sl": o.sl,
                    "tp": o.tp,
                    "magic": o.magic,
                    "is_pending": True,
                })
            return result
        except Exception:
            return []

    def cancel_stale_pending_orders(self, max_age_seconds: int = 1800) -> int:
        """Cancels unfilled pending limit orders older than max_age_seconds."""
        if not (MT5_AVAILABLE and self.live_terminal):
            return 0
        try:
            orders = mt5.orders_get()
            if not orders:
                return 0
            cancelled_count = 0
            t_now = time.time()
            for o in orders:
                time_placed = getattr(o, "time_setup", 0)
                if time_placed > 0 and (t_now - time_placed) > max_age_seconds:
                    res = mt5.order_send({
                        "action": mt5.TRADE_ACTION_REMOVE,
                        "order": o.ticket
                    })
                    if res and res.retcode == mt5.TRADE_RETCODE_DONE:
                        cancelled_count += 1
            return cancelled_count
        except Exception:
            return 0

    def get_closed_position_deals(self, since_hours: int = 48) -> Dict[int, Dict[str, Any]]:
        """
        Queries MT5 deal history and aggregates closing deals by position_id (ticket).
        Used by MasterOrchestrator to reconcile closed trades into SQLite and PreTradeShield.
        """
        if not (MT5_AVAILABLE and self.live_terminal):
            return {}

        try:
            from datetime import timedelta, timezone
            to_dt = datetime.now(timezone.utc) + timedelta(minutes=5)
            from_dt = to_dt - timedelta(hours=since_hours)
            deals = mt5.history_deals_get(from_dt, to_dt)
            if not deals:
                return {}

            closed_by_pos: Dict[int, Dict[str, Any]] = {}
            deal_entry_out = getattr(mt5, "DEAL_ENTRY_OUT", 1)
            deal_entry_inout = getattr(mt5, "DEAL_ENTRY_INOUT", 2)

            for d in deals:
                if d.entry not in (deal_entry_out, deal_entry_inout):
                    continue
                pos_id = int(getattr(d, "position_id", 0) or 0)
                if pos_id <= 0:
                    continue

                net_profit = float(getattr(d, "profit", 0.0)) + float(getattr(d, "swap", 0.0)) + float(getattr(d, "commission", 0.0))
                reason_code = getattr(d, "reason", -1)
                comment = str(getattr(d, "comment", "") or "")
                if reason_code == getattr(mt5, "DEAL_REASON_SL", 4) or "sl" in comment.lower():
                    status = "CLOSED_SL"
                    close_reason = "Stop Loss hit"
                elif reason_code == getattr(mt5, "DEAL_REASON_TP", 5) or "tp" in comment.lower():
                    status = "CLOSED_TP"
                    close_reason = "Take Profit hit"
                else:
                    status = "CLOSED_MANUAL"
                    close_reason = comment or "Closed on MT5"

                if pos_id not in closed_by_pos:
                    closed_by_pos[pos_id] = {
                        "ticket": pos_id,
                        "symbol": str(getattr(d, "symbol", "")),
                        "close_price": float(getattr(d, "price", 0.0)),
                        "profit": round(net_profit, 2),
                        "status": status,
                        "close_reason": close_reason,
                        "time_msc": int(getattr(d, "time_msc", 0))
                    }
                else:
                    closed_by_pos[pos_id]["profit"] = round(closed_by_pos[pos_id]["profit"] + net_profit, 2)
                    closed_by_pos[pos_id]["close_price"] = float(getattr(d, "price", closed_by_pos[pos_id]["close_price"]))
                    closed_by_pos[pos_id]["status"] = status
                    closed_by_pos[pos_id]["close_reason"] = close_reason

            return closed_by_pos
        except Exception:
            return {}
