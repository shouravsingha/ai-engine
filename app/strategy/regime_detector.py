"""
Regime Detector — Module 2.2
Determines market regime for XAUUSDm:
- "TREND": ADX M15 > 22 + EMA slope alignment
- "RANGE": ADX M15 < 18
- "SKIP": ATR too low (< 30% of baseline) or ATR spike (> 3.0x baseline)
- "CHOP": Default transitioning state (no strong trend, not pure range)

Outputs regime to Strategy Layer to determine setup validity and target multipliers.
"""

from typing import Dict, Any, Optional
import pandas as pd
import numpy as np

from app.config import cfg
from app.data.market_data import compute_adx, compute_atr, compute_ema, compute_ema_slope


class RegimeDetector:
    def __init__(self):
        self.trend_adx_min = cfg.regime.trend_adx_min
        self.range_adx_max = cfg.regime.range_adx_max
        self.ema_slope_lookback = cfg.regime.ema_slope_lookback
        self.skip_atr_min_pct = cfg.regime.skip_atr_min_pct
        self.skip_atr_spike_mult = cfg.regime.skip_atr_spike_mult

    def classify_regime(
        self,
        df_m15: pd.DataFrame,
        market_metrics: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Classifies M15 price action into a formal regime.

        Returns:
            {
                "regime": "TREND" | "RANGE" | "SKIP" | "CHOP",
                "trend_direction": "BULLISH" | "BEARISH" | "NEUTRAL",
                "adx_14": float,
                "atr_14": float,
                "ema_20_slope": float,
                "target_multiplier": float,
                "notes": str
            }
        """
        if df_m15.empty or len(df_m15) < 25:
            return {
                "regime": "SKIP",
                "trend_direction": "NEUTRAL",
                "adx_14": 0.0,
                "atr_14": 0.0,
                "ema_20_slope": 0.0,
                "target_multiplier": 1.0,
                "notes": "Insufficient candles (< 25 M15 bars)"
            }

        # Calculate metrics if not passed in
        closes = df_m15["close"]
        adx_series = compute_adx(df_m15, 14)
        atr_series = compute_atr(df_m15, 14)
        ema_20_series = compute_ema(closes, 20)

        current_adx = float(adx_series.iloc[-1])
        current_atr = float(atr_series.iloc[-1])
        ema_slope = compute_ema_slope(ema_20_series, self.ema_slope_lookback)

        # Baseline ATR (20-period average of ATR)
        baseline_atr = float(atr_series.tail(20).mean()) if len(atr_series) >= 20 else current_atr

        # 1. SKIP CHECK: ATR anomaly (too dead or abnormal news spike)
        if baseline_atr > 0.0:
            if current_atr < (baseline_atr * self.skip_atr_min_pct):
                return {
                    "regime": "SKIP",
                    "trend_direction": "NEUTRAL",
                    "adx_14": round(current_adx, 2),
                    "atr_14": round(current_atr, 2),
                    "ema_20_slope": round(ema_slope, 5),
                    "target_multiplier": 1.0,
                    "notes": f"ATR {current_atr:.2f} is too low (< {self.skip_atr_min_pct*100:.0f}% of avg {baseline_atr:.2f}). Liquidity frozen."
                }
            if current_atr > (baseline_atr * self.skip_atr_spike_mult):
                return {
                    "regime": "SKIP",
                    "trend_direction": "NEUTRAL",
                    "adx_14": round(current_adx, 2),
                    "atr_14": round(current_atr, 2),
                    "ema_20_slope": round(ema_slope, 5),
                    "target_multiplier": 1.0,
                    "notes": f"ATR {current_atr:.2f} spike detected (> {self.skip_atr_spike_mult}x avg {baseline_atr:.2f}). Volatility shock."
                }

        # 2. TREND REGIME: ADX M15 > 22 + EMA Slope confirmation
        # Slope threshold: abs(slope) >= 0.0003 indicates distinct direction on M15
        if current_adx >= self.trend_adx_min:
            if ema_slope > 0.0002:
                return {
                    "regime": "TREND",
                    "trend_direction": "BULLISH",
                    "adx_14": round(current_adx, 2),
                    "atr_14": round(current_atr, 2),
                    "ema_20_slope": round(ema_slope, 5),
                    "target_multiplier": 1.25,  # Allow larger targets in trend
                    "notes": f"Strong Bullish Trend: ADX {current_adx:.1f} > {self.trend_adx_min}, EMA20 slope {ema_slope:+.5f}."
                }
            elif ema_slope < -0.0002:
                return {
                    "regime": "TREND",
                    "trend_direction": "BEARISH",
                    "adx_14": round(current_adx, 2),
                    "atr_14": round(current_atr, 2),
                    "ema_20_slope": round(ema_slope, 5),
                    "target_multiplier": 1.25,
                    "notes": f"Strong Bearish Trend: ADX {current_adx:.1f} > {self.trend_adx_min}, EMA20 slope {ema_slope:+.5f}."
                }

        # 3. RANGE REGIME: ADX M15 < 18
        if current_adx <= self.range_adx_max:
            return {
                "regime": "RANGE",
                "trend_direction": "NEUTRAL",
                "adx_14": round(current_adx, 2),
                "atr_14": round(current_atr, 2),
                "ema_20_slope": round(ema_slope, 5),
                "target_multiplier": 1.0,  # Standard targets for liquidity sweep reversals
                "notes": f"Consolidation / Range: ADX {current_adx:.1f} < {self.range_adx_max}. Range sweeps prioritized."
            }

        # 4. CHOP / TRANSITION: 18 < ADX < 22 or flat slope
        return {
            "regime": "CHOP",
            "trend_direction": "BULLISH" if ema_slope > 0 else "BEARISH",
            "adx_14": round(current_adx, 2),
            "atr_14": round(current_atr, 2),
            "ema_20_slope": round(ema_slope, 5),
            "target_multiplier": 0.9,  # Tighter targets during chop
            "notes": f"Transition / Mild Trend: ADX {current_adx:.1f}. Requires higher confluence."
        }
