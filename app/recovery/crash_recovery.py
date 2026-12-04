"""
Crash Recovery — Module 6.2
On startup:
1. Reconciles open MT5 positions with the SQLite database.
2. Recovers state (entry, SL, TP, style, setup_type, volume).
3. Registers recovered positions into TradeManager so management (BE, trailing, time stop)
   resumes immediately without interruption.
"""

from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from app.trading.trade_manager import TradeManager
from app.data.db_manager import DatabaseManager


class CrashRecovery:
    def __init__(self, db_manager: DatabaseManager, trade_manager: TradeManager):
        self.db = db_manager
        self.tm = trade_manager

    def reconcile_and_resume(self, open_positions: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Reconciles open MT5 positions on startup.
        """
        if not open_positions:
            return {"status": "clean", "recovered_count": 0, "adopted_count": 0}

        recovered = []
        adopted = []

        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            for pos in open_positions:
                ticket = int(pos.get("ticket"))
                sym = str(pos.get("symbol", "XAUUSDm"))
                side = str(pos.get("side", "BUY")).upper()
                open_price = float(pos.get("open_price", 0.0))
                current_sl = float(pos.get("sl", 0.0))
                current_tp = float(pos.get("tp", 0.0))
                volume = float(pos.get("volume", 0.01))

                cursor.execute("SELECT * FROM trades WHERE ticket = ?", (ticket,))
                row = cursor.fetchone()

                if row:
                    style = "scalp" if "SCALP" in str(row["setup_type"] or "").upper() else "intraday"
                    self.tm.register_trade(
                        ticket=ticket,
                        style=style,
                        entry_price=open_price,
                        sl=current_sl,
                        tp=current_tp,
                        side=side,
                        volume=volume
                    )
                    # Check if BE was already set
                    if side == "BUY" and current_sl > open_price:
                        self.tm.managed_trades[ticket]["breakeven_set"] = True
                    elif side == "SELL" and current_sl < open_price and current_sl > 0:
                        self.tm.managed_trades[ticket]["breakeven_set"] = True

                    recovered.append(ticket)
                else:
                    # Adopted unrecorded position
                    style = "scalp"
                    self.tm.register_trade(
                        ticket=ticket,
                        style=style,
                        entry_price=open_price,
                        sl=current_sl,
                        tp=current_tp,
                        side=side,
                        volume=volume
                    )
                    # Insert record into database
                    self.db.record_trade_open({
                        "ticket": ticket,
                        "decision_id": None,
                        "symbol": sym,
                        "side": side,
                        "volume": volume,
                        "entry_price": open_price,
                        "stop_loss": current_sl,
                        "take_profit": current_tp,
                        "open_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                        "setup_type": "ADOPTED_CRASH_RECOVERY",
                        "session": "RECOVERY",
                        "regime": "UNKNOWN",
                        "spread_at_entry": 0.0,
                        "magic_number": 0
                    })
                    adopted.append(ticket)

        return {
            "status": "resumed",
            "recovered_count": len(recovered),
            "adopted_count": len(adopted),
            "recovered_tickets": recovered,
            "adopted_tickets": adopted
        }
