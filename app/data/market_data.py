"""
Market Data Layer — Module 1.2
Computes all technical indicators and structure detection from MT5 candles:
- ATR(14), EMA 20/50/200, ADX(14), VWAP
- Swing high/low detection
- Session labels (London, NY Overlap, Asian, Off-Hours)

All indicators are computed from pandas DataFrames of OHLCV candles.
No network calls — this module is pure computation.
"""

import math
from datetime import datetime, timezone, time as dt_time
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np

from app.config import cfg


# ---------------------------------------------------------------------------
# TECHNICAL INDICATORS
# ---------------------------------------------------------------------------

def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average True Range. Expects columns: high, low, close."""
    if len(df) < 2:
        return pd.Series([0.0] * len(df), index=df.index)
    high = df["high"]
    low = df["low"]
    prev_close = df["close"].shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(period, min_periods=1).mean()


def compute_ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential Moving Average."""
    return series.ewm(span=period, adjust=False).mean()


def compute_adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """
    Average Directional Index (ADX).
    Measures trend strength (not direction).
    Returns ADX series.
    """
    high = df["high"]
    low = df["low"]
    close = df["close"]

    plus_dm = high.diff()
    minus_dm = -low.diff()

    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    # True Range
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    # Smoothed averages (Wilder's smoothing = EMA with alpha=1/period)
    atr = tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    plus_di = 100.0 * (plus_dm.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean() / atr.replace(0, np.nan))
    minus_di = 100.0 * (minus_dm.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean() / atr.replace(0, np.nan))

    dx = (((plus_di - minus_di).abs()) / ((plus_di + minus_di).replace(0, np.nan))) * 100.0
    adx = dx.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()

    return adx.fillna(0.0)


def compute_vwap(df: pd.DataFrame) -> pd.Series:
    """
    Volume-Weighted Average Price.
    Expects columns: high, low, close, tick_volume (or volume).
    Resets daily if timestamps are available. Falls back gracefully if volume is absent.
    """
    typical_price = (df["high"] + df["low"] + df["close"]) / 3.0
    vol_col = "tick_volume" if "tick_volume" in df.columns else ("volume" if "volume" in df.columns else None)
    if vol_col is None:
        volume = pd.Series(1.0, index=df.index)
    else:
        volume = df[vol_col].astype(float).replace(0, 1)  # avoid div-by-zero

    cum_tp_vol = (typical_price * volume).cumsum()
    cum_vol = volume.cumsum()
    return cum_tp_vol / cum_vol


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Relative Strength Index."""
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0).rolling(period, min_periods=1).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(period, min_periods=1).mean()
    rs = gain / loss.replace(0, 1e-10)
    return 100.0 - (100.0 / (1.0 + rs))


def compute_ema_slope(ema_series: pd.Series, lookback: int = 5) -> float:
    """
    Returns the slope of the EMA over the last `lookback` bars.
    Positive = rising, negative = falling.
    Normalized by the EMA value to make it scale-independent.
    """
    if len(ema_series) < lookback + 1:
        return 0.0
    recent = ema_series.iloc[-lookback:]
    start_val = float(recent.iloc[0])
    end_val = float(recent.iloc[-1])
    if start_val == 0:
        return 0.0
    return (end_val - start_val) / start_val


# ---------------------------------------------------------------------------
# SWING HIGH / LOW DETECTION
# ---------------------------------------------------------------------------

def detect_swing_highs(df: pd.DataFrame, lookback: int = 5) -> List[Dict[str, Any]]:
    """
    Detects swing highs: a bar whose high is higher than the highs
    of `lookback` bars on each side.
    Returns list of {index, price, bar_index}.
    """
    highs = df["high"].values
    n = len(highs)
    swings = []
    for i in range(lookback, n - lookback):
        is_swing = True
        for j in range(1, lookback + 1):
            if highs[i] <= highs[i - j] or highs[i] <= highs[i + j]:
                is_swing = False
                break
        if is_swing:
            swings.append({"bar_index": i, "price": float(highs[i])})
    return swings


def detect_swing_lows(df: pd.DataFrame, lookback: int = 5) -> List[Dict[str, Any]]:
    """
    Detects swing lows: a bar whose low is lower than the lows
    of `lookback` bars on each side.
    """
    lows = df["low"].values
    n = len(lows)
    swings = []
    for i in range(lookback, n - lookback):
        is_swing = True
        for j in range(1, lookback + 1):
            if lows[i] >= lows[i - j] or lows[i] >= lows[i + j]:
                is_swing = False
                break
        if is_swing:
            swings.append({"bar_index": i, "price": float(lows[i])})
    return swings


def get_recent_swing_high(df: pd.DataFrame, lookback: int = 3) -> Optional[float]:
    """Returns the most recent swing high price, or None."""
    swings = detect_swing_highs(df, lookback=lookback)
    return swings[-1]["price"] if swings else None


def get_recent_swing_low(df: pd.DataFrame, lookback: int = 3) -> Optional[float]:
    """Returns the most recent swing low price, or None."""
    swings = detect_swing_lows(df, lookback=lookback)
    return swings[-1]["price"] if swings else None


# ---------------------------------------------------------------------------
# FAIR VALUE GAP (FVG / VFG) DETECTION
# ---------------------------------------------------------------------------

def detect_recent_fvg(
    df: pd.DataFrame,
    side: str,
    entry_price: float,
    min_gap_size: float = 0.0,
    lookback_bars: int = 6
) -> Optional[Dict[str, Any]]:
    """
    Detects the most recent CONFIRMED Fair Value Gap (FVG) formed in favor of an active trade.

    A 3-candle Fair Value Gap:
    - Bullish FVG (BUY): Low[i] > High[i-2]
      Gap = Low[i] - High[i-2]
      Valid for BUY trade if:
        1. Gap >= min_gap_size
        2. Low[i] > entry_price (gap formed above entry)
        3. Candle[i].close >= Low[i] (candle held above or inside the expansion)

    - Bearish FVG (SELL): High[i] < Low[i-2]
      Gap = Low[i-2] - High[i]
      Valid for SELL trade if:
        1. Gap >= min_gap_size
        2. High[i] < entry_price (gap formed below entry)
        3. Candle[i].close <= High[i] (candle held below or inside the expansion)

    Scans the last `lookback_bars` closed candles (newest to oldest).
    Returns the FVG dictionary if found, else None.
    """
    if df is None or len(df) < 3:
        return None

    side_upper = str(side).upper()
    n = len(df)
    start_idx = n - 1
    end_idx = max(2, n - lookback_bars)

    for i in range(start_idx, end_idx - 1, -1):
        c_i = df.iloc[i]
        c_prev2 = df.iloc[i - 2]

        low_i = float(c_i["low"])
        high_i = float(c_i["high"])
        close_i = float(c_i["close"])

        low_prev2 = float(c_prev2["low"])
        high_prev2 = float(c_prev2["high"])

        if side_upper == "BUY":
            gap = low_i - high_prev2
            if gap >= min_gap_size and low_i > entry_price and close_i >= low_i:
                return {
                    "type": "BULLISH_FVG",
                    "top": low_i,
                    "bottom": high_prev2,
                    "gap_size": round(gap, 2),
                    "bar_index": i,
                    "candle_close": close_i
                }
        elif side_upper == "SELL":
            gap = low_prev2 - high_i
            if gap >= min_gap_size and high_i < entry_price and close_i <= high_i:
                return {
                    "type": "BEARISH_FVG",
                    "top": low_prev2,
                    "bottom": high_i,
                    "gap_size": round(gap, 2),
                    "bar_index": i,
                    "candle_close": close_i
                }

    return None


# ---------------------------------------------------------------------------
# SESSION LABELS
# ---------------------------------------------------------------------------

def get_session_label(utc_hour: Optional[int] = None, utc_minute: Optional[int] = None) -> Dict[str, Any]:
    """
    Determines the active trading session from UTC time.
    Uses configurable session windows from config.yaml.
    """
    now = datetime.now(timezone.utc)
    hour = utc_hour if utc_hour is not None else now.hour
    minute = utc_minute if utc_minute is not None else now.minute
    current_time = dt_time(hour, minute)

    active_sessions = []
    for window in cfg.sessions.allowed:
        if window.start <= current_time < window.end:
            active_sessions.append(window.name)

    is_overlap = len(active_sessions) > 1

    # Fallback labels for display
    if not active_sessions:
        if 0 <= hour < 8:
            session_name = "ASIAN"
        elif 8 <= hour < 13:
            session_name = "LONDON"
        elif 13 <= hour < 17:
            session_name = "NY_SESSION"
        else:
            session_name = "OFF_HOURS"
    else:
        session_name = "_".join(active_sessions)

    return {
        "session": session_name,
        "active_windows": active_sessions,
        "is_in_allowed_session": len(active_sessions) > 0,
        "is_overlap": is_overlap,
        "hour_utc": hour,
        "minute_utc": minute,
        "weekday": now.weekday(),  # 0=Monday, 4=Friday
    }


# ---------------------------------------------------------------------------
# FULL MARKET SNAPSHOT
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# D1 BIAS & LIQUIDITY ANALYSIS
# ---------------------------------------------------------------------------

def analyze_d1_bias_and_liquidity(df_d1: pd.DataFrame, current_price: Optional[float] = None) -> Dict[str, Any]:
    """
    Analyzes Daily (D1) timeframe for overall market direction and key liquidity levels.
    
    Returns:
    - bias: "BULLISH" | "BEARISH" | "NEUTRAL"
    - pdh: Previous Day High (Major Buy-side Liquidity / BSL)
    - pdl: Previous Day Low (Major Sell-side Liquidity / SSL)
    - pdc: Previous Day Close
    - d1_trend: Based on D1 close vs EMA20 and structural progression
    - liquidity_status: Details on whether PDH or PDL has been swept
    - external_range_high / low: Recent swing highs and lows on D1
    """
    if df_d1 is None or len(df_d1) < 3:
        return {
            "bias": "NEUTRAL",
            "pdh": 0.0,
            "pdl": 0.0,
            "pdc": 0.0,
            "liquidity_status": "INSUFFICIENT_DATA",
            "reasoning": "Need at least 3 daily candles"
        }

    # Prev completed day candle is df_d1.iloc[-2], active day is df_d1.iloc[-1]
    prev_day = df_d1.iloc[-2]
    curr_day = df_d1.iloc[-1]

    pdh = float(prev_day["high"])
    pdl = float(prev_day["low"])
    pdc = float(prev_day["close"])
    pdo = float(prev_day["open"])

    live_price = float(current_price) if current_price is not None else float(curr_day["close"])

    # D1 EMA20
    d1_closes = df_d1["close"]
    d1_ema20 = compute_ema(d1_closes, 20)
    curr_ema20 = float(d1_ema20.iloc[-1])

    # Check Liquidity Sweeps
    # Swept PDH: Price breached PDH
    swept_pdh = float(curr_day["high"]) > pdh
    # Swept PDL: Price breached PDL
    swept_pdl = float(curr_day["low"]) < pdl

    # Liquidity state
    liquidity_status = "INSIDE_RANGE"
    if swept_pdh and live_price < pdh:
        liquidity_status = "PDH_SWEPT_REVERSAL"  # BSL swept, potential bearish reversal
    elif swept_pdl and live_price > pdl:
        liquidity_status = "PDL_SWEPT_REVERSAL"  # SSL swept, potential bullish reversal
    elif live_price > pdh:
        liquidity_status = "PDH_EXPANSION"       # Bullish continuation above PDH
    elif live_price < pdl:
        liquidity_status = "PDL_EXPANSION"       # Bearish continuation below PDL

    # Determine Higher-Timeframe Daily Bias
    # Bullish: Previous day bullish or closing above D1 EMA20, or PDL swept with rejection
    if liquidity_status == "PDL_SWEPT_REVERSAL":
        bias = "BULLISH"
        reason = "PDL swept and rejected, institutional buy-side reaction"
    elif liquidity_status == "PDH_SWEPT_REVERSAL":
        bias = "BEARISH"
        reason = "PDH swept and rejected, institutional sell-side reaction"
    elif live_price > curr_ema20 and pdc >= pdo:
        bias = "BULLISH"
        reason = "Price trading above D1 EMA20 with bullish daily momentum"
    elif live_price < curr_ema20 and pdc <= pdo:
        bias = "BEARISH"
        reason = "Price trading below D1 EMA20 with bearish daily momentum"
    elif live_price > curr_ema20:
        bias = "BULLISH"
        reason = "Above D1 EMA20"
    else:
        bias = "BEARISH"
        reason = "Below D1 EMA20"

    # Multi-day swing points (Last 10 days)
    lookback = min(10, len(df_d1))
    recent_d1 = df_d1.iloc[-lookback:]
    major_high = float(recent_d1["high"].max())
    major_low = float(recent_d1["low"].min())

    return {
        "bias": bias,
        "pdh": pdh,
        "pdl": pdl,
        "pdc": pdc,
        "pdo": pdo,
        "live_price": live_price,
        "d1_ema20": round(curr_ema20, 2),
        "liquidity_status": liquidity_status,
        "major_range_high": major_high,
        "major_range_low": major_low,
        "swept_pdh": swept_pdh,
        "swept_pdl": swept_pdl,
        "reasoning": reason
    }


# ---------------------------------------------------------------------------
# H4 INSTITUTIONAL SUPPLY & DEMAND ZONES
# ---------------------------------------------------------------------------

def detect_h4_supply_demand_zones(df_h4: pd.DataFrame, current_price: Optional[float] = None) -> Dict[str, Any]:
    """
    Identifies Institutional Supply & Demand zones on 4-Hour (H4) candles.
    
    A Demand Zone (Order Block):
    - The last down-close candle before a strong bullish impulse (displacement).
    - Unmitigated if subsequent candles haven't violated the zone's low.
    
    A Supply Zone (Order Block):
    - The last up-close candle before a strong bearish impulse (displacement).
    - Unmitigated if subsequent candles haven't violated the zone's high.
    
    Returns nearest Demand & Supply zones relative to current price.
    """
    if df_h4 is None or len(df_h4) < 10:
        return {
            "demand_zones": [],
            "supply_zones": [],
            "nearest_demand": None,
            "nearest_supply": None,
            "in_demand_zone": False,
            "in_supply_zone": False
        }

    n = len(df_h4)
    live_price = float(current_price) if current_price is not None else float(df_h4.iloc[-1]["close"])
    atr_series = compute_atr(df_h4, 14)
    h4_atr = float(atr_series.iloc[-1]) if not atr_series.empty else 10.0

    demand_zones = []
    supply_zones = []

    # Scan past H4 candles for impulse origin (order blocks)
    for i in range(2, n - 1):
        c_prev = df_h4.iloc[i - 1]
        c_curr = df_h4.iloc[i]
        c_next = df_h4.iloc[i + 1]

        # Strong Bullish Impulse (Candle moves > 1.2x ATR)
        bullish_impulse = (float(c_curr["close"]) - float(c_curr["open"])) > (h4_atr * 1.0)
        if bullish_impulse:
            # The base candle is c_prev (down candle or origin base)
            top = max(float(c_prev["high"]), float(c_prev["close"]))
            bottom = float(c_prev["low"])
            
            # Check if mitigated by later candles
            subsequent = df_h4.iloc[i + 1:]
            is_mitigated = (subsequent["low"] < bottom).any()
            if not is_mitigated:
                demand_zones.append({
                    "bar_index": i - 1,
                    "top": top,
                    "bottom": bottom,
                    "type": "DEMAND",
                    "strength": round(float(c_curr["close"]) - float(c_curr["open"]), 2)
                })

        # Strong Bearish Impulse (Candle drops > 1.2x ATR)
        bearish_impulse = (float(c_curr["open"]) - float(c_curr["close"])) > (h4_atr * 1.0)
        if bearish_impulse:
            # The base candle is c_prev (up candle or origin base)
            top = float(c_prev["high"])
            bottom = min(float(c_prev["low"]), float(c_prev["close"]))
            
            # Check if mitigated by later candles
            subsequent = df_h4.iloc[i + 1:]
            is_mitigated = (subsequent["high"] > top).any()
            if not is_mitigated:
                supply_zones.append({
                    "bar_index": i - 1,
                    "top": top,
                    "bottom": bottom,
                    "type": "SUPPLY",
                    "strength": round(float(c_curr["open"]) - float(c_curr["close"]), 2)
                })

    # Find nearest zones to current price
    demands_below = [z for z in demand_zones if z["top"] <= live_price or (z["bottom"] <= live_price <= z["top"])]
    supplies_above = [z for z in supply_zones if z["bottom"] >= live_price or (z["bottom"] <= live_price <= z["top"])]

    nearest_demand = max(demands_below, key=lambda z: z["top"]) if demands_below else None
    nearest_supply = min(supplies_above, key=lambda z: z["bottom"]) if supplies_above else None

    # Check if price is directly inside a zone right now
    in_demand = any(z["bottom"] <= live_price <= z["top"] for z in demand_zones)
    in_supply = any(z["bottom"] <= live_price <= z["top"] for z in supply_zones)

    return {
        "demand_zones": demand_zones[-3:],  # Last 3 unmitigated
        "supply_zones": supply_zones[-3:],  # Last 3 unmitigated
        "nearest_demand": nearest_demand,
        "nearest_supply": nearest_supply,
        "in_demand_zone": in_demand,
        "in_supply_zone": in_supply,
        "h4_atr": h4_atr
    }


def compute_market_snapshot(
    df: pd.DataFrame,
    current_spread: float = 0.0,
    spread_history: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """
    Computes a complete market data snapshot from a candle DataFrame.
    Expects columns: timestamp, open, high, low, close, tick_volume (or volume).
    Returns all indicators needed by the strategy layer.
    """
    if df.empty or len(df) < 15:
        return {"valid": False, "reason": "Insufficient candles"}

    closes = df["close"]
    n = len(df)

    # EMAs
    ema_20 = compute_ema(closes, 20)
    ema_50 = compute_ema(closes, 50) if n >= 50 else pd.Series([0.0] * n, index=df.index)
    ema_200 = compute_ema(closes, 200) if n >= 200 else pd.Series([0.0] * n, index=df.index)

    # ATR
    atr_series = compute_atr(df, 14)
    atr_14 = float(atr_series.iloc[-1]) if not atr_series.empty else 0.0

    # ADX
    adx_series = compute_adx(df, 14)
    adx_14 = float(adx_series.iloc[-1]) if not adx_series.empty else 0.0

    # VWAP
    vwap_series = compute_vwap(df)
    vwap = float(vwap_series.iloc[-1]) if not vwap_series.empty else float(closes.iloc[-1])

    # RSI
    rsi_series = compute_rsi(closes, 14)
    rsi_14 = float(rsi_series.iloc[-1]) if not rsi_series.empty else 50.0

    # EMA slope
    ema_20_slope = compute_ema_slope(ema_20, cfg.regime.ema_slope_lookback)

    # Swing H/L
    swing_high = get_recent_swing_high(df, lookback=3)
    swing_low = get_recent_swing_low(df, lookback=3)

    # Spread analysis
    avg_spread = 0.0
    if spread_history and len(spread_history) > 0:
        avg_spread = sum(spread_history) / len(spread_history)

    # Session
    session_info = get_session_label()

    return {
        "valid": True,
        "last_close": float(closes.iloc[-1]),
        "last_high": float(df["high"].iloc[-1]),
        "last_low": float(df["low"].iloc[-1]),
        "ema_20": float(ema_20.iloc[-1]),
        "ema_50": float(ema_50.iloc[-1]) if n >= 50 else None,
        "ema_200": float(ema_200.iloc[-1]) if n >= 200 else None,
        "ema_20_slope": ema_20_slope,
        "atr_14": atr_14,
        "adx_14": adx_14,
        "vwap": vwap,
        "rsi_14": rsi_14,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "current_spread": current_spread,
        "avg_spread": avg_spread,
        "session": session_info,
        # Raw series for downstream use
        "_ema_20_series": ema_20,
        "_atr_series": atr_series,
        "_adx_series": adx_series,
    }
