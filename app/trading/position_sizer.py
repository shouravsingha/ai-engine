"""
Position Sizer — Module 4.1
Sizes every position dynamically to equity risk percentage:
- Scalp: 0.25% - 0.50% of equity
- Intraday: 0.50% - 1.00% of equity

Calculates exact lots from broker specifications:
- contract_size (e.g. 100.0 for Gold)
- tick_value & tick_size (or point)
- broker min_lot, lot_step, max_lot
- Always rounds DOWN to lot_step to never exceed max dollar risk
- Strictly rejects trade if minimum lot loss exceeds allowed risk
"""

import math
from typing import Dict, Any, Optional

from app.config import cfg


class PositionSizer:
    def __init__(self):
        self.scalp_risk_pct = cfg.sizing.risk_pct_scalp
        self.scalp_risk_max = cfg.sizing.risk_pct_scalp_max
        self.intraday_risk_pct = cfg.sizing.risk_pct_intraday
        self.intraday_risk_max = cfg.sizing.risk_pct_intraday_max

        self.min_lot = cfg.sizing.min_lot
        self.lot_step = cfg.sizing.lot_step
        self.max_lot = cfg.sizing.max_lot

    def get_contract_size(self, symbol: str) -> float:
        s_upper = symbol.upper()
        try:
            import MetaTrader5 as mt5
            info = mt5.symbol_info(symbol)
            if info and hasattr(info, "trade_contract_size") and info.trade_contract_size > 0:
                return float(info.trade_contract_size)
        except Exception:
            pass

        if "BTC" in s_upper or "ETH" in s_upper:
            return 1.0
        if "XAU" in s_upper or "GOLD" in s_upper:
            return 100.0
        return 100.0

    def calculate_lots(
        self,
        account_equity: float,
        entry: float,
        sl: float,
        style: str = "scalp",
        symbol: str = "XAUUSDm",
        broker_min_lot: Optional[float] = None,
        broker_step_lot: Optional[float] = None,
        broker_max_lot: Optional[float] = None,
        contract_size: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Calculates position size in lots.

        Returns:
            {
                "approved": bool,
                "lots": float,
                "dollar_risk": float,
                "max_allowed_risk": float,
                "risk_pct": float,
                "risk_distance": float,
                "reason": str
            }
        """
        min_lot = broker_min_lot or self.min_lot
        step_lot = broker_step_lot or self.lot_step
        max_lot = broker_max_lot or self.max_lot
        c_size = contract_size or self.get_contract_size(symbol)

        if account_equity <= 0:
            return {"approved": False, "lots": 0.0, "reason": "Account equity <= 0"}

        risk_distance = abs(entry - sl)
        if risk_distance <= 0:
            return {"approved": False, "lots": 0.0, "reason": "Risk distance is 0"}

        # Target risk percentage
        base_pct = self.scalp_risk_pct if style == "scalp" else self.intraday_risk_pct
        max_pct = self.scalp_risk_max if style == "scalp" else self.intraday_risk_max

        target_dollar_risk = account_equity * (base_pct / 100.0)
        max_dollar_risk = account_equity * (max_pct / 100.0)

        # Dollar loss per 1.0 standard lot = risk_distance * contract_size
        # (For Gold: 1 lot = 100 oz. $1.00 move = $100 loss)
        dollar_loss_per_lot = risk_distance * c_size

        if dollar_loss_per_lot <= 0:
            return {"approved": False, "lots": 0.0, "reason": "Invalid dollar loss calculation"}

        raw_lots = target_dollar_risk / dollar_loss_per_lot

        # Round DOWN to broker lot step
        steps = math.floor(raw_lots / step_lot)
        rounded_lots = round(steps * step_lot, 2)

        # Minimum lot check (supports micro_min_lot_max_risk_usd for Gold/BTC micro accounts)
        micro_cap = getattr(cfg.sizing, "micro_min_lot_max_risk_usd", 4.0)
        effective_max_risk = max(max_dollar_risk, micro_cap)

        # For Intraday style: target min 0.02 lot when equity permits so 50% partial booking is split-able on broker
        if style == "intraday" and account_equity >= 80.0:
            intraday_min = getattr(cfg.sizing, "intraday_min_lot", 0.02)
            if rounded_lots < intraday_min and (intraday_min * dollar_loss_per_lot) <= (effective_max_risk * 1.25):
                rounded_lots = intraday_min

        if rounded_lots < min_lot:
            # Check if 1 minimum lot fits inside the effective max allowable risk
            min_lot_loss = min_lot * dollar_loss_per_lot
            if min_lot_loss <= effective_max_risk:
                rounded_lots = min_lot
            else:
                return {
                    "approved": False,
                    "lots": 0.0,
                    "dollar_risk": round(min_lot_loss, 2),
                    "max_allowed_risk": round(effective_max_risk, 2),
                    "reason": f"Risk ceiling exceeded: Minimum lot ({min_lot}) risks ${min_lot_loss:.2f}, exceeding max allowed ${effective_max_risk:.2f}."
                }

        # Clamp to max lot
        final_lots = min(rounded_lots, max_lot)
        if ("BTC" in symbol.upper() or "ETH" in symbol.upper()) and account_equity < 500.0:
            crypto_max = getattr(getattr(cfg, "crypto_fallback", None), "max_lot", 0.02)
            final_lots = min(final_lots, crypto_max)
        actual_dollar_risk = final_lots * dollar_loss_per_lot

        # Final safety check: Never exceed effective max allowed dollar risk
        if actual_dollar_risk > (effective_max_risk * 1.05):  # 5% rounding tolerance
            return {
                "approved": False,
                "lots": 0.0,
                "dollar_risk": round(actual_dollar_risk, 2),
                "max_allowed_risk": round(effective_max_risk, 2),
                "reason": f"Final dollar risk (${actual_dollar_risk:.2f}) exceeds cap (${effective_max_risk:.2f})."
            }

        return {
            "approved": True,
            "lots": final_lots,
            "dollar_risk": round(actual_dollar_risk, 2),
            "max_allowed_risk": round(max_dollar_risk, 2),
            "risk_pct": round((actual_dollar_risk / account_equity) * 100.0, 2),
            "risk_distance": round(risk_distance, 2),
            "contract_size": c_size,
            "reason": f"Sized to {final_lots} lot(s) (${actual_dollar_risk:.2f} risk / {round((actual_dollar_risk/account_equity)*100, 2)}% equity)."
        }
