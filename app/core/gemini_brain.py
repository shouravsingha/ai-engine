"""
Gemini Brain — Module 3.1
HARD ARCHITECTURE RULE: Gemini proposes; deterministic code decides.

Gemini outputs structured JSON only:
{
    "bias": "BUY" | "SELL" | "NEUTRAL",
    "setup_type": "TREND_PULLBACK" | "LIQUIDITY_SWEEP" | "BREAKOUT_RETEST" | "NONE",
    "entry": float,
    "sl": float,
    "tp": float,
    "confidence": float,
    "confluences": List[str],
    "reasoning": str
}

Fail-safe: Any malformed output, network error, timeout, or confidence < min_confidence
strictly produces a NO_TRADE veto proposal.
"""

import os
import json
import time
import requests
from typing import Dict, Any, List, Optional, Tuple

from app.config import cfg


SYSTEM_PROMPT = """You are a senior quantitative and institutional ICT/SMC trading analyst evaluating Gold (XAUUSDm) and Cryptocurrencies (BTCUSDm, ETHUSDm).
Your task is to analyze institutional multi-timeframe market data, Order Flow (Delta, CVD, Absorption, Stacked Imbalance), and deterministic candidates to propose trade setups with human-like precision and safety.

INSTITUTIONAL FRAMEWORK HIERARCHY:
1. Daily (D1): Major Market Direction & Liquidity Sweeps (Previous Day High/Low sweeps).
2. 4-Hour (H4): Institutional Supply & Demand Zones (Unmitigated Order Blocks).
3. 1-Hour (H1): Market Structure Shift (MSS), Intermediate Trend, and H1 Fair Value Gaps (FVG).
4. 15-Minute (M15): Breakouts, Retests, and Liquidity Sweep Reversals (CHoCH).
5. 5-Minute (M5): FVG Mitigation, Displacement Candle & Order Flow Confirmation.
6. 1-Minute (M1): Precision Trigger (Rejection wick + aligned delta), tight structural SL, minimal slippage.

ALLOWED SETUPS ONLY:
1. FVG_MITIGATION: Mitigation of an unmitigated Fair Value Gap with equilibrium defense and aligned Order Flow.
2. BREAKOUT_RETEST: Retest of a broken key structure level that holds with aligned momentum.
3. MTF_INSTITUTIONAL_PIPELINE: Top-down alignment across D1, H4, H1, M15, M5, and M1.
4. TREND_PULLBACK: Pullback to EMA20 / VWAP / key structure with rejection wick in the direction of the HTF trend.
5. LIQUIDITY_SWEEP: Reversal after a prior swing high/low was swept with a wick and price closed back inside.

HARD RULES:
- Never trade against the HTF directional bias unless a clear D1/M15 liquidity sweep reversal (CHoCH) is confirmed.
- Never propose BUY into opposing bearish Order Flow (Stacked Sell Imbalance / Bearish Absorption), or SELL into opposing bullish Order Flow (Stacked Buy Imbalance / Bullish Absorption).
- Avoid buying directly into an unmitigated H4 Supply Zone, or selling directly into an unmitigated H4 Demand Zone.
- Minimum 3 confluences required for any trade proposal.
- Stop loss must be placed beyond market structure + buffer. Never place SL at exact round numbers (.00 or .50).
- Minimum Risk:Reward: 1:1.2 for scalps, 1:1.8 for intraday.
- If there is no clear A+ institutional setup, output "bias": "NEUTRAL" and "setup_type": "NONE".

You must output valid JSON only matching this schema without any markdown formatting, triple backticks, or extra commentary:
{
    "bias": "BUY" | "SELL" | "NEUTRAL",
    "setup_type": "FVG_MITIGATION" | "BREAKOUT_RETEST" | "MTF_INSTITUTIONAL_PIPELINE" | "TREND_PULLBACK" | "LIQUIDITY_SWEEP" | "NONE",
    "entry": 0.0,
    "sl": 0.0,
    "tp": 0.0,
    "confidence": 0.0,
    "confluences": ["confluence 1", "confluence 2", "confluence 3"],
    "reasoning": "brief institutional rationale explaining top-down and Order Flow alignment"
}
"""


class GeminiBrain:
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        self.model = cfg.gemini.model
        self.fallback_models = list(getattr(cfg.gemini, "fallback_models", ["gemini-flash-latest", "gemini-2.5-flash-lite"]))
        self.min_confidence = float(cfg.gemini.min_confidence)
        self.timeout = cfg.gemini.timeout_seconds
        self._last_error_ts = 0.0
        self._last_error_reason = ""

    def is_configured(self) -> bool:
        return bool(self.api_key and len(self.api_key) > 10)

    @staticmethod
    def _strip_markdown_json(text: str) -> str:
        cleaned = text.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned[7:]
        if cleaned.startswith("```"):
            cleaned = cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        return cleaned.strip()

    def _call_gemini_json(self, request_body: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
        """Calls Gemini generateContent with automatic 404 model fallback and JSON parsing."""
        if (time.time() - self._last_error_ts) < 15.0 and self._last_error_reason:
            return None, self._last_error_reason

        models_to_try = [self.model] + [m for m in self.fallback_models if m != self.model]
        last_err = "Gemini API error: unknown"

        for model_name in models_to_try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={self.api_key}"
            try:
                resp = requests.post(url, json=request_body, timeout=self.timeout)
                if resp.status_code == 404:
                    last_err = f"Gemini API returned status 404 for {model_name}."
                    continue
                if resp.status_code in (429, 500, 503):
                    last_err = f"Gemini API returned status {resp.status_code}: {resp.text[:100]}"
                    continue
                if resp.status_code != 200:
                    last_err = f"Gemini API returned status {resp.status_code}: {resp.text[:100]}"
                    break

                data = resp.json()
                candidates = data.get("candidates", [])
                if not candidates:
                    return None, "Gemini returned empty candidates."

                content_text = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                if not content_text:
                    return None, "Gemini returned empty response text."

                self._last_error_ts = 0.0
                self._last_error_reason = ""
                return json.loads(self._strip_markdown_json(content_text)), ""
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                last_err = f"Gemini API exception: {str(e)}"
                continue
            except Exception as e:
                last_err = f"Gemini API exception: {str(e)}"
                break

        self._last_error_ts = time.time()
        self._last_error_reason = last_err
        return None, last_err

    def generate_proposal(
        self,
        symbol: str,
        style: str,  # "scalp" or "intraday"
        htf_bias: str,
        regime_data: Dict[str, Any],
        market_snapshot: Dict[str, Any],
        setup_candidates: List[Dict[str, Any]],
        mtf_context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Sends market state to Gemini and extracts structured JSON proposal.
        Fail-safe: Always returns a standardized dictionary.
        """
        fallback_no_trade = {
            "approved": False,
            "bias": "NEUTRAL",
            "setup_type": "NONE",
            "entry": 0.0,
            "sl": 0.0,
            "tp": 0.0,
            "confidence": 0.0,
            "confluences": [],
            "reasoning": "No API key configured or fallback engaged.",
            "raw_response": None
        }

        if not self.is_configured():
            return fallback_no_trade

        payload_context = {
            "symbol": symbol,
            "style": style,
            "htf_bias": htf_bias,
            "regime": regime_data,
            "market_snapshot": {
                "last_close": market_snapshot.get("last_close"),
                "ema_20": market_snapshot.get("ema_20"),
                "ema_50": market_snapshot.get("ema_50"),
                "ema_200": market_snapshot.get("ema_200"),
                "atr_14": market_snapshot.get("atr_14"),
                "adx_14": market_snapshot.get("adx_14"),
                "vwap": market_snapshot.get("vwap"),
                "rsi_14": market_snapshot.get("rsi_14"),
                "swing_high": market_snapshot.get("swing_high"),
                "swing_low": market_snapshot.get("swing_low"),
                "current_spread": market_snapshot.get("current_spread"),
                "session": market_snapshot.get("session", {}).get("session"),
            },
            "deterministic_candidates": setup_candidates
        }

        if mtf_context:
            payload_context["institutional_mtf_context"] = mtf_context

        request_body = {
            "systemInstruction": {
                "parts": [{"text": SYSTEM_PROMPT}]
            },
            "contents": [{
                "parts": [{"text": f"Evaluate this {symbol} market state and propose trade:\n{json.dumps(payload_context, indent=2)}"}]
            }],
            "generationConfig": {
                "temperature": cfg.gemini.temperature,
                "maxOutputTokens": cfg.gemini.max_output_tokens,
                "responseMimeType": "application/json"
            }
        }

        try:
            parsed, err = self._call_gemini_json(request_body)
            if parsed is None:
                fallback_no_trade["reasoning"] = err or "Gemini fallback engaged."
                return fallback_no_trade

            bias = str(parsed.get("bias", "NEUTRAL")).upper()
            setup_type = str(parsed.get("setup_type", "NONE")).upper()
            confidence = float(parsed.get("confidence", 0.0))
            entry = float(parsed.get("entry", 0.0))
            sl = float(parsed.get("sl", 0.0))
            tp = float(parsed.get("tp", 0.0))
            confluences = list(parsed.get("confluences", []))
            reasoning = str(parsed.get("reasoning", "Gemini structured proposal"))

            if confidence < self.min_confidence:
                return {
                    "approved": False,
                    "bias": "NEUTRAL",
                    "setup_type": setup_type,
                    "entry": entry,
                    "sl": sl,
                    "tp": tp,
                    "confidence": confidence,
                    "confluences": confluences,
                    "reasoning": f"Low confidence ({confidence}% < {self.min_confidence}% threshold). Vetoed.",
                    "raw_response": parsed
                }

            if bias not in ("BUY", "SELL"):
                return {
                    "approved": False,
                    "bias": "NEUTRAL",
                    "setup_type": "NONE",
                    "entry": 0.0,
                    "sl": 0.0,
                    "tp": 0.0,
                    "confidence": confidence,
                    "confluences": confluences,
                    "reasoning": "Gemini bias is NEUTRAL.",
                    "raw_response": parsed
                }

            return {
                "approved": True,
                "bias": bias,
                "setup_type": setup_type,
                "entry": round(entry, 2),
                "sl": round(sl, 2),
                "tp": round(tp, 2),
                "confidence": confidence,
                "confluences": confluences,
                "reasoning": reasoning,
                "raw_response": parsed
            }

        except Exception as e:
            fallback_no_trade["reasoning"] = f"Failed to parse Gemini output: {str(e)}"
            return fallback_no_trade

    def evaluate_trade_management(
        self,
        trade_info: Dict[str, Any],
        market_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Human-like AI Supervisor:
        Before modifying SL (moving to breakeven), trailing, or closing an open position,
        Gemini is consulted to confirm whether the market structure safely justifies the action.
        If Gemini says NO / unapproved, code takes NO ACTION.
        """
        fallback_decision = {
            "approved": False,
            "action": "HOLD",
            "confidence": 0.0,
            "reasoning": "Gemini fallback engaged: No action taken without explicit AI approval."
        }

        if not self.is_configured():
            return fallback_decision

        prompt_text = (
            f"You are an elite quantitative and human-like institutional trade supervisor.\n"
            f"Decide whether to APPROVE or REJECT a proposed position management action.\n\n"
            f"OPEN TRADE DETAILS:\n"
            f"- Symbol: {trade_info.get('symbol')}\n"
            f"- Side: {trade_info.get('side')}\n"
            f"- Entry Price: {trade_info.get('entry_price')}\n"
            f"- Current Price: {trade_info.get('current_price')}\n"
            f"- Current SL: {trade_info.get('current_sl')}\n"
            f"- Proposed New SL: {trade_info.get('proposed_sl')}\n"
            f"- Floating Profit: ${trade_info.get('profit', 0.0)}\n\n"
            f"MARKET CONTEXT:\n"
            f"- Current Spread: {market_context.get('spread')}\n"
            f"- ATR(14): {market_context.get('atr_14')}\n"
            f"- Trigger Reason: {market_context.get('reason')}\n\n"
            f"DECISION CRITERIA:\n"
            f"1. A trade must be given breathing room to develop. Never choke a trade prematurely.\n"
            f"2. Only approve moving SL to Breakeven if market displacement has formed clear protection (e.g. FVG or strong rejection wick) and current price is safely ahead of the proposed SL.\n"
            f"3. Approve partial profit booking (50%) when healthy expansion has occurred, locking in profit while keeping a runner.\n"
            f"4. If market structure shows an opposing reversal against the trade (e.g. bearish displacement/breakdown against a BUY), approve profit booking or exit before gains are wiped.\n"
            f"5. If there is any flaw in the proposed action, fix it or output approved: false (HOLD).\n\n"
            f"Output JSON only matching this schema:\n"
            f"{{\n"
            f'    "approved": true,\n'
            f'    "action": "MODIFY_SL_BREAKEVEN" | "PARTIAL_CLOSE" | "CLOSE_POSITION" | "HOLD",\n'
            f'    "confidence": 85.0,\n'
            f'    "reasoning": "brief human-trader reasoning"\n'
            f"}}"
        )

        try:
            req_body = {
                "contents": [{"parts": [{"text": prompt_text}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "maxOutputTokens": 300,
                    "responseMimeType": "application/json"
                }
            }
            parsed, err = self._call_gemini_json(req_body)
            if parsed is None:
                fallback_decision["reasoning"] = err or "Gemini fallback engaged."
                return fallback_decision

            approved = bool(parsed.get("approved", False))
            conf = float(parsed.get("confidence", 0.0))
            reasoning = str(parsed.get("reasoning", "Gemini evaluation complete."))

            if approved and conf >= self.min_confidence:
                return {
                    "approved": True,
                    "action": str(parsed.get("action", "MODIFY_SL_BREAKEVEN")),
                    "confidence": conf,
                    "reasoning": reasoning
                }
            else:
                return {
                    "approved": False,
                    "action": "HOLD",
                    "confidence": conf,
                    "reasoning": reasoning if not approved else f"Confidence {conf}% < threshold {self.min_confidence}%"
                }

        except Exception as e:
            fallback_decision["reasoning"] = f"Gemini evaluation exception: {str(e)}. Defaulting to HOLD."
            return fallback_decision
