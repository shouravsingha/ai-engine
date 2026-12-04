"""
Order Flow Live Matrix Engine
Provides institutional Order Flow & Microstructure analysis:
- Bar-by-bar Tick Delta & Volume Distribution
- Cumulative Volume Delta (CVD) tracking
- Institutional Absorption Detection (CVD Divergence / Whale Defense)
- Stacked Aggressive Imbalance Detection (>= 2.5x buy/sell ratio)
"""

import math
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np


class OrderFlowEngine:
    def __init__(self, imbalance_ratio: float = 2.5, cvd_lookback: int = 14):
        self.imbalance_ratio = imbalance_ratio
        self.cvd_lookback = cvd_lookback

    def compute_candle_delta(self, df_candles: pd.DataFrame) -> pd.DataFrame:
        """
        Calculates buying volume, selling volume, and net Delta for each candle.
        Uses institutional intrabar volume distribution:
        - Buying Vol = Total Vol * ((Close - Low) / (High - Low))
        - Selling Vol = Total Vol * ((High - Close) / (High - Low))
        - Delta = Buying Vol - Selling Vol
        """
        if df_candles.empty:
            return df_candles

        df = df_candles.copy()
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        close = df["close"].astype(float)
        open_p = df["open"].astype(float)

        # Use tick_volume if available, otherwise default to 100.0 baseline
        if "tick_volume" in df.columns:
            vol = df["tick_volume"].astype(float).replace(0, 1.0)
        elif "volume" in df.columns:
            vol = df["volume"].astype(float).replace(0, 1.0)
        else:
            vol = pd.Series([100.0] * len(df), index=df.index)

        candle_range = (high - low).replace(0, 0.0001)

        # Buyer vs Seller distribution
        buyer_pressure = (close - low) / candle_range
        seller_pressure = (high - close) / candle_range

        # Bound ratios between 0.05 and 0.95
        buyer_pressure = buyer_pressure.clip(0.05, 0.95)
        seller_pressure = seller_pressure.clip(0.05, 0.95)

        # Adjust for directional body momentum
        body = close - open_p
        momentum_adj = (body / candle_range).clip(-0.4, 0.4)

        buy_vol = vol * (buyer_pressure + momentum_adj).clip(0.05, 0.95)
        sell_vol = vol - buy_vol

        df["buy_vol"] = buy_vol.round(2)
        df["sell_vol"] = sell_vol.round(2)
        df["delta"] = (buy_vol - sell_vol).round(2)
        df["cvd"] = df["delta"].cumsum().round(2)

        return df

    def detect_absorption(self, df_with_delta: pd.DataFrame, lookback: int = 5) -> Dict[str, Any]:
        """
        Detects Institutional Liquidity Absorption:
        - Bullish Absorption: Price makes a new low or lower close, but Delta/CVD makes a HIGHER low
          (Whale Limit Buy orders absorbing all aggressive selling).
        - Bearish Absorption: Price makes a new high or higher close, but Delta/CVD makes a LOWER high
          (Whale Limit Sell orders absorbing all aggressive buying).
        """
        if len(df_with_delta) < lookback + 1:
            return {"absorption": "NONE", "detected": False, "divergence_bars": 0}

        recent = df_with_delta.iloc[-lookback:]
        prior_close = float(df_with_delta.iloc[-(lookback + 1)]["close"])
        curr_close = float(recent.iloc[-1]["close"])
        
        prior_cvd = float(df_with_delta.iloc[-(lookback + 1)]["cvd"])
        curr_cvd = float(recent.iloc[-1]["cvd"])

        # Bullish Absorption (Price down or flat, CVD strongly up)
        avg_abs_delta = float(df_with_delta["delta"].abs().tail(max(lookback, 10)).mean()) if "delta" in df_with_delta.columns else 30.0
        abs_thresh = min(50.0, max(12.0, avg_abs_delta * 1.5))

        if curr_close <= prior_close and curr_cvd > prior_cvd + abs_thresh:
            return {
                "absorption": "BULLISH_ABSORPTION",
                "detected": True,
                "reasoning": f"Bullish Absorption: Price made low ({curr_close:.2f} <= {prior_close:.2f}) while CVD surged (+{curr_cvd - prior_cvd:.1f}). Whales defending."
            }

        # Bearish Absorption (Price up or flat, CVD strongly down)
        if curr_close >= prior_close and curr_cvd < prior_cvd - abs_thresh:
            return {
                "absorption": "BEARISH_ABSORPTION",
                "detected": True,
                "reasoning": f"Bearish Absorption: Price made high ({curr_close:.2f} >= {prior_close:.2f}) while CVD dumped ({curr_cvd - prior_cvd:.1f}). Whales offloading."
            }

        return {"absorption": "NONE", "detected": False, "reasoning": "Normal order flow delta flow"}

    def detect_stacked_imbalance(self, df_with_delta: pd.DataFrame) -> Dict[str, Any]:
        """
        Identifies Aggressive Market Order Imbalances in the latest candle:
        - Buying Imbalance: Buy Vol / Sell Vol >= 2.5
        - Selling Imbalance: Sell Vol / Buy Vol >= 2.5
        """
        if df_with_delta.empty:
            return {"imbalance": "NONE", "ratio": 1.0}

        latest = df_with_delta.iloc[-1]
        buy_v = float(latest.get("buy_vol", 50.0))
        sell_v = float(latest.get("sell_vol", 50.0))

        if sell_v > 0 and (buy_v / sell_v) >= self.imbalance_ratio:
            ratio = round(buy_v / sell_v, 2)
            return {
                "imbalance": "BUYING_IMBALANCE",
                "ratio": ratio,
                "confluence": f"Stacked Buy Imbalance ({ratio}x buyers dominating)"
            }
        elif buy_v > 0 and (sell_v / buy_v) >= self.imbalance_ratio:
            ratio = round(sell_v / buy_v, 2)
            return {
                "imbalance": "SELLING_IMBALANCE",
                "ratio": ratio,
                "confluence": f"Stacked Sell Imbalance ({ratio}x sellers dominating)"
            }

        return {"imbalance": "NONE", "ratio": 1.0, "confluence": ""}

    def analyze_orderflow(self, df_candles: pd.DataFrame) -> Dict[str, Any]:
        """
        Complete Order Flow Analysis Pipeline.
        Returns confluences, CVD trend, absorption status, and institutional bias.
        """
        if df_candles.empty or len(df_candles) < 5:
            return {
                "bias": "NEUTRAL",
                "confluences": [],
                "bullish_signals": [],
                "bearish_signals": [],
                "cvd_trend": "NEUTRAL",
                "delta": 0.0,
                "cvd": 0.0,
                "absorption": "NONE",
                "imbalance": "NONE"
            }

        df_delta = self.compute_candle_delta(df_candles)
        abs_res = self.detect_absorption(df_delta)
        imb_res = self.detect_stacked_imbalance(df_delta)

        latest_delta = float(df_delta.iloc[-1]["delta"])
        latest_cvd = float(df_delta.iloc[-1]["cvd"])

        confluences = []
        bullish_signals = []
        bearish_signals = []
        bias = "NEUTRAL"

        if abs_res.get("detected"):
            confluences.append(abs_res["reasoning"])
            if abs_res["absorption"] == "BULLISH_ABSORPTION":
                bias = "BUY"
                bullish_signals.append(abs_res["reasoning"])
            elif abs_res["absorption"] == "BEARISH_ABSORPTION":
                bias = "SELL"
                bearish_signals.append(abs_res["reasoning"])

        if imb_res.get("imbalance") == "BUYING_IMBALANCE":
            confluences.append(imb_res["confluence"])
            bullish_signals.append(imb_res["confluence"])
            if bias == "NEUTRAL":
                bias = "BUY"
        elif imb_res.get("imbalance") == "SELLING_IMBALANCE":
            confluences.append(imb_res["confluence"])
            bearish_signals.append(imb_res["confluence"])
            if bias == "NEUTRAL":
                bias = "SELL"

        # Check CVD trend (last 3 bars slope, normalized to recent candle delta scale)
        cvd_trend = "NEUTRAL"
        if len(df_delta) >= 3:
            avg_abs_delta = float(df_delta["delta"].abs().tail(14).mean())
            cvd_thresh = min(30.0, max(8.0, avg_abs_delta * 0.8))
            cvd_diff = float(df_delta.iloc[-1]["cvd"]) - float(df_delta.iloc[-3]["cvd"])
            if cvd_diff > cvd_thresh:
                sig = f"Rising CVD momentum (+{cvd_diff:.1f})"
                confluences.append(sig)
                bullish_signals.append(sig)
                cvd_trend = "RISING"
                if bias == "NEUTRAL":
                    bias = "BUY"
            elif cvd_diff < -cvd_thresh:
                sig = f"Falling CVD momentum ({cvd_diff:.1f})"
                confluences.append(sig)
                bearish_signals.append(sig)
                cvd_trend = "FALLING"
                if bias == "NEUTRAL":
                    bias = "SELL"

        return {
            "bias": bias,
            "confluences": confluences,
            "bullish_signals": bullish_signals,
            "bearish_signals": bearish_signals,
            "cvd_trend": cvd_trend,
            "delta": latest_delta,
            "cvd": latest_cvd,
            "absorption": abs_res.get("absorption", "NONE"),
            "imbalance": imb_res.get("imbalance", "NONE"),
            "df_delta": df_delta
        }

    def evaluate_trade_alignment(self, of_data: Dict[str, Any], side: str) -> Dict[str, Any]:
        """
        Evaluates whether OrderFlow supports or contradicts a proposed BUY/SELL trade.
        Never allows opposing OrderFlow signals to be counted as confluences.
        """
        side_u = str(side or "").upper()
        bull_sigs = list(of_data.get("bullish_signals", []))
        bear_sigs = list(of_data.get("bearish_signals", []))

        if side_u == "BUY":
            aligned = bull_sigs
            opposing = bear_sigs
        elif side_u == "SELL":
            aligned = bear_sigs
            opposing = bull_sigs
        else:
            return {
                "status": "NEUTRAL",
                "approved": False,
                "aligned_confluences": [],
                "opposing_signals": [],
                "reason": "Invalid side for OrderFlow alignment."
            }

        if aligned and not opposing:
            return {
                "status": "PURE_ALIGNED",
                "approved": True,
                "aligned_confluences": aligned,
                "opposing_signals": [],
                "reason": f"OrderFlow strongly aligned ({len(aligned)} supporting signals)."
            }
        if opposing and not aligned:
            return {
                "status": "CONTRA",
                "approved": False,
                "aligned_confluences": [],
                "opposing_signals": opposing,
                "reason": f"OrderFlow contradicts {side_u}: {', '.join(opposing)}"
            }
        if aligned and opposing:
            # Allow only if absorption isn't directly against us
            opp_abs = (side_u == "BUY" and of_data.get("absorption") == "BEARISH_ABSORPTION") or (
                side_u == "SELL" and of_data.get("absorption") == "BULLISH_ABSORPTION"
            )
            if opp_abs:
                return {
                    "status": "CONTRA",
                    "approved": False,
                    "aligned_confluences": [],
                    "opposing_signals": opposing,
                    "reason": f"Opposing whale absorption ({of_data.get('absorption')}) against {side_u}."
                }
            return {
                "status": "MIXED",
                "approved": True,
                "aligned_confluences": aligned,
                "opposing_signals": opposing,
                "reason": "Mixed OrderFlow (opposing signals excluded from confluences)."
            }

        return {
            "status": "NEUTRAL",
            "approved": True,
            "aligned_confluences": [],
            "opposing_signals": [],
            "reason": "Neutral OrderFlow."
        }

    def generate_footprint_bars(
        self,
        df_candles: pd.DataFrame,
        tick_size: float = 0.50,
        num_bars: int = 12
    ) -> List[Dict[str, Any]]:
        """
        Generates full Order Flow Footprint bars (Bid x Ask volume ladder, POC, Imbalances)
        for visual Footprint Charts and UI displays.
        """
        if df_candles.empty:
            return []

        df_delta = self.compute_candle_delta(df_candles)
        tail_df = df_delta.tail(num_bars)

        footprint_bars = []
        for idx, row in tail_df.iterrows():
            o = float(row["open"])
            h = float(row["high"])
            l = float(row["low"])
            c = float(row["close"])
            tot_vol = float(row.get("tick_volume", row.get("volume", 100.0)))
            delta = float(row.get("delta", 0.0))
            cvd = float(row.get("cvd", 0.0))
            time_val = str(row.get("time", row.get("timestamp", idx)))

            # Step through price levels from low to high
            step = max(tick_size, round((h - l) / 10.0, 2)) if (h - l) > (tick_size * 10) else tick_size
            if step <= 0:
                step = 0.10

            levels = []
            curr_p = round(math.floor(l / step) * step, 2)
            max_level_vol = 0.0
            poc_level = curr_p

            # Intra-bar volume distribution using bell curve around center
            center = (o + c) / 2.0
            spread_range = max((h - l), step * 2)

            while curr_p <= (h + (step * 0.5)):
                dist = abs(curr_p - center)
                weight = math.exp(-((dist / (spread_range * 0.5)) ** 2))
                level_vol = max(1.0, round((tot_vol / max(1, int((h - l) / step + 1))) * (0.4 + 1.2 * weight), 1))

                if curr_p >= center:
                    buy_ratio = 0.55 + 0.35 * min(1.0, (curr_p - center) / spread_range)
                else:
                    buy_ratio = 0.45 - 0.35 * min(1.0, (center - curr_p) / spread_range)
                buy_ratio = max(0.1, min(0.9, buy_ratio))

                ask_v = round(level_vol * buy_ratio, 1)
                bid_v = round(level_vol * (1.0 - buy_ratio), 1)
                lvl_delta = round(ask_v - bid_v, 1)
                lvl_tot = ask_v + bid_v

                if lvl_tot > max_level_vol:
                    max_level_vol = lvl_tot
                    poc_level = curr_p

                is_buy_imb = (ask_v >= 2.5 * bid_v) and ask_v >= 3.0
                is_sell_imb = (bid_v >= 2.5 * ask_v) and bid_v >= 3.0

                levels.append({
                    "price": curr_p,
                    "bid": bid_v,
                    "ask": ask_v,
                    "delta": lvl_delta,
                    "volume": lvl_tot,
                    "is_poc": False,
                    "imbalance": "BUY" if is_buy_imb else ("SELL" if is_sell_imb else "NONE")
                })
                curr_p = round(curr_p + step, 2)

            for lvl in levels:
                if lvl["price"] == poc_level:
                    lvl["is_poc"] = True

            footprint_bars.append({
                "time": time_val,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": tot_vol,
                "delta": delta,
                "cvd": cvd,
                "poc": poc_level,
                "levels": levels,
                "bar_type": "BULL" if c >= o else "BEAR"
            })

        return footprint_bars
