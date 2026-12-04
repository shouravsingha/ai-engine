"""
Chart Exporter — Institutional MTF Visualizer Data Bridge
Exports real-time institutional analysis and active trade setups to MT5 files directory
for native on-chart drawing via the Institutional_MTF_Overlay MQL5 indicator.
"""

import os
import json
from typing import Dict, Any, Optional

MT5_DATA_DIR = r"C:\Users\HP\AppData\Roaming\MetaQuotes\Terminal\53785E099C927DB68A545C249CDBCE06\MQL5\Files"


def export_mtf_chart_data(
    symbol: str,
    d1_data: Dict[str, Any],
    h4_data: Dict[str, Any],
    h1_data: Dict[str, Any],
    m15_data: Dict[str, Any],
    m5_data: Dict[str, Any],
    m1_data: Dict[str, Any],
    active_trade: Optional[Dict[str, Any]] = None,
    output_dir: Optional[str] = None
) -> bool:
    """
    Exports institutional levels and trade setup to mtf_visual_levels.txt and mtf_visual_levels.json.
    """
    target_dir = output_dir or MT5_DATA_DIR
    try:
        os.makedirs(target_dir, exist_ok=True)
    except Exception:
        pass

    # Extract key values safely
    pdh = float(d1_data.get("pdh", 0.0))
    pdl = float(d1_data.get("pdl", 0.0))
    d1_bias = str(d1_data.get("bias", "NEUTRAL")).upper()
    d1_status = str(d1_data.get("liquidity_status", "NONE"))

    # H4 zones (Order Blocks)
    nearest_demand = h4_data.get("nearest_demand") or {}
    h4_dem_low = float(nearest_demand.get("bottom", nearest_demand.get("zone_low", 0.0)))
    h4_dem_high = float(nearest_demand.get("top", nearest_demand.get("zone_high", 0.0)))

    nearest_supply = h4_data.get("nearest_supply") or {}
    h4_sup_low = float(nearest_supply.get("bottom", nearest_supply.get("zone_low", 0.0)))
    h4_sup_high = float(nearest_supply.get("top", nearest_supply.get("zone_high", 0.0)))
    h4_atr = float(h4_data.get("h4_atr", 0.0))

    # H1 FVG, EMAs & Trend
    h1_trend = str(h1_data.get("trend", "NEUTRAL")).upper()
    h1_ema20 = float(h1_data.get("ema_20", 0.0))
    h1_ema50 = float(h1_data.get("ema_50", 0.0))
    h1_fvg = h1_data.get("bullish_fvg") or h1_data.get("bearish_fvg") or {}
    h1_fvg_top = float(h1_fvg.get("top", h1_fvg.get("gap_top", 0.0)))
    h1_fvg_bot = float(h1_fvg.get("bottom", h1_fvg.get("gap_bottom", 0.0)))
    h1_fvg_type = str(h1_fvg.get("type", "NONE"))

    # M15 Structure (CHoCH, Swings & ATR)
    m15_choch = float(m15_data.get("key_level", 0.0))
    m15_swing_high = float(m15_data.get("swing_high", 0.0))
    m15_swing_low = float(m15_data.get("swing_low", 0.0))
    m15_struct = str(m15_data.get("structure_state", "NONE"))
    m15_bias = str(m15_data.get("bias", "NEUTRAL")).upper()
    m15_atr = float(m15_data.get("atr_14", 0.0))

    # M5 Confirmation & M1 Trigger
    m5_conf = 1 if m5_data.get("confirmed") else 0
    m5_type = str(m5_data.get("displacement_type", "NONE"))
    m1_trig = 1 if m1_data.get("triggered") else 0
    m1_type = str(m1_data.get("trigger_type", "NONE"))

    # Trade Setup
    trade = active_trade or {}
    t_ticket = trade.get("ticket", 0)
    t_side = trade.get("side", "NONE")
    t_vol = float(trade.get("volume", 0.0))
    t_entry = float(trade.get("open_price", trade.get("entry", 0.0)))
    t_sl = float(trade.get("sl", 0.0))
    t_tp = float(trade.get("tp", 0.0))
    t_profit = float(trade.get("profit", 0.0))

    # Trade Setup
    trade = active_trade or {}
    t_ticket = trade.get("ticket", 0)
    t_side = trade.get("side", "NONE")
    t_vol = float(trade.get("volume", 0.0))
    t_entry = float(trade.get("open_price", trade.get("entry", 0.0)))
    t_sl = float(trade.get("sl", 0.0))
    t_tp = float(trade.get("tp", 0.0))
    t_profit = float(trade.get("profit", 0.0))

    # Build KEY=VALUE lines
    lines = [
        f"SYMBOL={symbol}",
        f"D1_PDH={pdh:.2f}",
        f"D1_PDL={pdl:.2f}",
        f"D1_BIAS={d1_bias}",
        f"D1_STATUS={d1_status}",
        f"H4_DEMAND_LOW={h4_dem_low:.2f}",
        f"H4_DEMAND_HIGH={h4_dem_high:.2f}",
        f"H4_SUPPLY_LOW={h4_sup_low:.2f}",
        f"H4_SUPPLY_HIGH={h4_sup_high:.2f}",
        f"H4_ATR={h4_atr:.2f}",
        f"H1_TREND={h1_trend}",
        f"H1_EMA20={h1_ema20:.2f}",
        f"H1_EMA50={h1_ema50:.2f}",
        f"H1_FVG_TOP={h1_fvg_top:.2f}",
        f"H1_FVG_BOTTOM={h1_fvg_bot:.2f}",
        f"H1_FVG_TYPE={h1_fvg_type}",
        f"M15_CHOCH={m15_choch:.2f}",
        f"M15_SWING_HIGH={m15_swing_high:.2f}",
        f"M15_SWING_LOW={m15_swing_low:.2f}",
        f"M15_ATR={m15_atr:.2f}",
        f"M15_STRUCTURE={m15_struct}",
        f"M15_BIAS={m15_bias}",
        f"M5_CONFIRMED={m5_conf}",
        f"M5_TYPE={m5_type}",
        f"M1_TRIGGERED={m1_trig}",
        f"M1_TYPE={m1_type}",
        f"TRADE_TICKET={t_ticket}",
        f"TRADE_SIDE={t_side}",
        f"TRADE_VOL={t_vol:.2f}",
        f"TRADE_ENTRY={t_entry:.2f}",
        f"TRADE_SL={t_sl:.2f}",
        f"TRADE_TP={t_tp:.2f}",
        f"TRADE_PROFIT={t_profit:.2f}"
    ]

    txt_content = "\n".join(lines)
    txt_path_sym = os.path.join(target_dir, f"mtf_visual_levels_{symbol}.txt")
    txt_path_def = os.path.join(target_dir, "mtf_visual_levels.txt")
    json_path = os.path.join(target_dir, f"mtf_visual_levels_{symbol}.json")

    json_payload = {line.split("=")[0]: line.split("=")[1] for line in lines if "=" in line}

    try:
        with open(txt_path_sym, "w", encoding="utf-8") as f:
            f.write(txt_content)
        with open(txt_path_def, "w", encoding="utf-8") as f:
            f.write(txt_content)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_payload, f, indent=2)
        return True
    except Exception as e:
        print(f"Error exporting MTF chart levels: {e}")
        return False
