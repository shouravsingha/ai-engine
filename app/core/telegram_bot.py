"""
Autonomous Telegram Sentinel Bot (TradingAI)
Upgraded with commands:
/status, /pause, /resume, /closeall, /report, /suggest
Alerts for entries, partials, BE moves, exits, and vetoes.
No hardcoded credentials.
"""

import os
import requests
import threading
import time
import hashlib
from datetime import datetime
from typing import Dict, Any, Optional, Callable

from app.config import cfg


class TelegramSentinelBot:
    def __init__(
        self,
        token: Optional[str] = None,
        chat_id: Optional[str] = None,
        command_handler: Optional[Callable[[str], str]] = None
    ):
        self.token = token or os.environ.get("TELEGRAM_TOKEN", "")
        self.chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")
        self.command_handler = command_handler
        self.base_url = f"https://api.telegram.org/bot{self.token}" if self.token else ""
        self.last_update_id = 0
        self.is_running = False
        self._sent_messages_cache: Dict[str, float] = {}
        self.dedup_cooldown_seconds: float = cfg.telegram.dedup_cooldown_seconds

    def is_configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def send_message(self, message: str, force: bool = False, dedup_key: Optional[str] = None) -> bool:
        """Sends an HTML formatted alert to Telegram asynchronously with deduplication."""
        if not self.is_configured():
            return False

        now = time.time()
        if len(self._sent_messages_cache) > 200:
            self._sent_messages_cache = {
                k: v for k, v in self._sent_messages_cache.items()
                if (now - v) < self.dedup_cooldown_seconds
            }

        cache_key = dedup_key or hashlib.md5(message.strip().encode("utf-8")).hexdigest()
        if not force:
            last_sent = self._sent_messages_cache.get(cache_key)
            if last_sent and (now - last_sent) < self.dedup_cooldown_seconds:
                return False

        self._sent_messages_cache[cache_key] = now

        def _post():
            url = f"{self.base_url}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            }
            try:
                requests.post(url, json=payload, timeout=5)
            except Exception:
                pass

        threading.Thread(target=_post, daemon=True).start()
        return True

    def send_entry_alert(self, trade: Dict[str, Any]) -> bool:
        """Dispatches structured entry alert."""
        if not cfg.telegram.alert_on_entry:
            return False

        side_emoji = "🟢 BUY (LONG)" if trade["side"] == "BUY" else "🔴 SELL (SHORT)"
        msg = f"""
🏛️ <b>DISCIPLINED TRADE ENTRY | {trade.get('symbol', 'XAUUSDm')}</b>

⚡ <b>Action:</b> {side_emoji}
🏷️ <b>Setup:</b> <code>{trade.get('setup_type', 'QUANT_SETUP')}</code>
📍 <b>Entry Price:</b> <code>${trade['entry_price']:,.2f}</code>
🛡️ <b>Stop Loss:</b> <code>${trade['stop_loss']:,.2f}</code>
🎯 <b>Take Profit:</b> <code>${trade['take_profit']:,.2f}</code>
⚖️ <b>Risk:Reward:</b> 1:{trade.get('rrr', trade.get('risk_reward_ratio', 2.0))}
💰 <b>Lots:</b> <code>{trade.get('volume', 0.01)}</code> (${trade.get('dollar_risk', 0.0):.2f} Risk)
🎫 <b>Ticket:</b> <code>#{trade.get('ticket', 0)}</code>

<i>Reasoning: {trade.get('reasoning', 'Multi-confluence institutional trigger.')}</i>
"""
        return self.send_message(msg)

    def send_partial_alert(self, ticket: int, volume: float, reason: str) -> bool:
        """Dispatches partial close alert."""
        if not cfg.telegram.alert_on_partial:
            return False
        msg = f"""
💰 <b>PARTIAL PROFIT HARVESTED</b>

🎫 <b>Ticket:</b> <code>#{ticket}</code>
📉 <b>Volume Closed:</b> <code>{volume}</code> lot(s)
📝 <b>Reason:</b> {reason}
"""
        return self.send_message(msg)

    def send_breakeven_alert(self, ticket: int, new_sl: float, reason: str) -> bool:
        """Dispatches breakeven shield alert."""
        if not cfg.telegram.alert_on_be_move:
            return False
        msg = f"""
🛡️ <b>BREAKEVEN SHIELD ARMED</b>

🎫 <b>Ticket:</b> <code>#{ticket}</code>
🔒 <b>New Stop Loss:</b> <code>${new_sl:,.2f}</code>
✅ <b>Risk Status:</b> 100% Risk-Free (Cost-Covered)
📝 <b>Details:</b> {reason}
"""
        return self.send_message(msg)

    def send_exit_alert(self, trade: Dict[str, Any], balance: float) -> bool:
        """Dispatches trade settlement alert."""
        if not cfg.telegram.alert_on_exit:
            return False

        pnl = float(trade.get("realized_pnl", trade.get("profit", 0.0)))
        pnl_emoji = "🎉 PROFIT" if pnl >= 0 else "🛑 LOSS"
        msg = f"""
🔔 <b>TRADE SETTLED | {trade.get('symbol', 'XAUUSDm')}</b>

Outcome: <b>{pnl_emoji}</b>
Realized PnL: <b>${pnl:+,.2f}</b>
Realized R: <b>{trade.get('realized_r', 0.0):+.2f}R</b>
Account Equity: <b>${balance:,.2f} USD</b>
Exit Reason: {trade.get('close_reason', 'Closed at target or stop')}
"""
        return self.send_message(msg)

    def send_veto_alert(self, reason: str) -> bool:
        """Dispatches risk engine veto notification."""
        if not cfg.telegram.alert_on_veto:
            return False
        msg = f"🛑 <b>PRE-TRADE SHIELD VETO:</b>\n{reason}"
        return self.send_message(msg, dedup_key=reason[:40])

    def start_polling(self):
        """Polls for incoming Telegram commands in background."""
        if self.is_running or not self.is_configured():
            return
        self.is_running = True

        def poll_loop():
            while self.is_running:
                try:
                    url = f"{self.base_url}/getUpdates"
                    params = {"offset": self.last_update_id + 1, "timeout": 15}
                    res = requests.get(url, params=params, timeout=20)
                    if res.status_code == 200:
                        data = res.json()
                        for update in data.get("result", []):
                            self.last_update_id = update["update_id"]
                            msg = update.get("message", {})
                            text = msg.get("text", "").strip()
                            chat_id = str(msg.get("chat", {}).get("id", ""))

                            if chat_id == self.chat_id and text:
                                reply = self.handle_command(text)
                                if reply:
                                    self.send_message(reply, force=True)
                except Exception:
                    pass
                time.sleep(2)

        threading.Thread(target=poll_loop, daemon=True).start()

    def handle_command(self, text: str) -> str:
        cmd = text.lower().strip()
        if cmd in ("/start", "/help"):
            return """
🏛️ <b>AI Engine Command Center</b>

/status - Live engine, MT5 connection & positions
/pause - Pause new order generation
/resume - Resume live order generation
/closeall - Emergency flatten all open MT5 positions
/report - Today's performance summary
/suggest - MAE/MFE threshold optimization suggestions
"""
        if self.command_handler:
            return self.command_handler(text)
        return ""
