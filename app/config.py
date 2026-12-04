"""
Typed configuration loader for the AI Engine.
Reads config.yaml once at startup and provides a frozen, typed Config object.
All modules import `cfg` from here — no magic numbers anywhere else.
"""

import os
import yaml
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from datetime import time as dt_time

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml")
ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")


def _load_env_file(path: str = ENV_PATH):
    """Loads KEY=VALUE pairs from .env into os.environ without external dependencies."""
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key:
                    os.environ.setdefault(key, val)
    except Exception:
        pass


_load_env_file()


def _parse_time(t_str: str) -> dt_time:
    """Parse 'HH:MM' string into datetime.time."""
    parts = t_str.strip().split(":")
    return dt_time(int(parts[0]), int(parts[1]))


# ---------------------------------------------------------------------------
# Data classes for each config section
# ---------------------------------------------------------------------------

@dataclass
class SessionWindow:
    name: str
    start: dt_time
    end: dt_time


@dataclass
class SessionsConfig:
    allowed: List[SessionWindow] = field(default_factory=list)
    no_trade_friday_after_utc: dt_time = field(default_factory=lambda: dt_time(20, 0))
    auto_flatten_friday_metals: bool = True
    friday_flatten_time_utc: dt_time = field(default_factory=lambda: dt_time(21, 30))
    rollover_blackout_start_utc: dt_time = field(default_factory=lambda: dt_time(21, 45))
    rollover_blackout_end_utc: dt_time = field(default_factory=lambda: dt_time(22, 15))


@dataclass
class SpreadConfig:
    max_absolute: float = 0.45
    max_relative_to_avg: float = 1.5
    rolling_avg_window_minutes: int = 60
    abnormal_multiplier: float = 2.0


@dataclass
class NewsConfig:
    blackout_before_minutes: int = 30
    blackout_after_minutes: int = 15
    auto_fetch_forexfactory: bool = True
    refresh_interval_hours: int = 6
    high_impact_events: List[str] = field(default_factory=list)


@dataclass
class LearningConfig:
    enable_auto_quarantine: bool = True
    min_samples_for_quarantine: int = 10
    hq_learner_enabled: bool = True
    hq_auto_apply: bool = False
    hq_bucket_quarantine_enabled: bool = True
    hq_quarantine_min_samples: int = 15
    hq_quarantine_max_pf: float = 0.85
    hq_quarantine_max_avg_r: float = -0.15
    hq_lookback_days: int = 14
    hq_rollback_check_trades: int = 20


@dataclass
class ScalpEngineConfig:
    use_virtual_sl_tp: bool = True
    allow_m1_fast_scalp_gold: bool = False
    enforce_virtual_sl: bool = True
    target_profit_pips: float = 18.0
    min_close_profit_usd: float = 1.60
    crypto_min_close_profit_usd: float = 0.30
    max_profit_run_pips: float = 30.0
    trail_giveback_pct: float = 0.25
    catastrophic_loss_usd: float = 4.50
    instant_reentry_cooldown_sec: int = 15
    m1_cooldown_bars: int = 5
    require_pullback_validation: bool = True


@dataclass
class DailyLimitsConfig:
    max_loss_pct: float = 2.0
    max_trades_per_day: int = 6
    consecutive_loss_pause_minutes: int = 15
    consecutive_loss_threshold: int = 2
    stop_day_after_consecutive: int = 3
    max_open_positions: int = 1
    max_open_gold_positions: int = 1
    max_open_crypto_positions: int = 2
    max_open_intraday_positions: int = 1
    max_open_scalp_positions: int = 2
    max_open_intraday_different_bias: int = 2
    bypass_daily_limits: bool = False
    streak_cooldown_even_when_bypassed: bool = True
    symbol_cooldown_minutes: int = 15
    block_same_symbol_opposite_side: bool = True
    correlation_shield_enabled: bool = True
    max_same_direction_portfolio: int = 2


@dataclass
class RegimeConfig:
    trend_adx_min: float = 22.0
    range_adx_max: float = 18.0
    ema_slope_lookback: int = 5
    skip_atr_min_pct: float = 0.3
    skip_atr_spike_mult: float = 3.0


@dataclass
class SetupTimingConfig:
    bias_tf: str = "M15"
    setup_tf: str = "M5"
    trigger_tf: str = "M1"


@dataclass
class StrategyConfig:
    min_confluences: int = 3
    trade_htf_direction_only: bool = True
    allowed_setups: List[str] = field(default_factory=list)
    pullback_ema_periods: List[int] = field(default_factory=lambda: [20])
    pullback_rejection_body_ratio: float = 0.4
    pullback_use_vwap: bool = True
    sweep_lookback_bars: int = 20
    sweep_min_pips: float = 0.30
    sweep_require_displacement: bool = True
    breakout_retest_tolerance_atr: float = 0.3
    breakout_min_hold_bars: int = 2
    scalp: SetupTimingConfig = field(default_factory=SetupTimingConfig)
    intraday: SetupTimingConfig = field(default_factory=lambda: SetupTimingConfig(bias_tf="H1", setup_tf="M15", trigger_tf="M5"))


@dataclass
class SLTPConfig:
    sl_structure_buffer_atr_min: float = 0.5
    sl_structure_buffer_atr_max: float = 1.0
    avoid_round_number_buffer: float = 0.15
    max_sl_distance_atr_mult: float = 2.5
    min_sl_vs_spread_mult: float = 3.0
    min_rr_scalp: float = 1.5
    min_rr_intraday: float = 2.0
    tp_default_r_scalp: float = 2.0
    tp_default_r_intraday: float = 2.5
    tp_max_r: float = 3.0


@dataclass
class SizingConfig:
    risk_pct_scalp: float = 0.25
    risk_pct_scalp_max: float = 0.50
    risk_pct_intraday: float = 0.50
    risk_pct_intraday_max: float = 1.00
    intraday_min_lot: float = 0.02
    micro_min_lot_max_risk_usd: float = 3.50
    min_lot: float = 0.01
    lot_step: float = 0.01
    max_lot: float = 1.00


@dataclass
class TradeManagerTierConfig:
    partial_close_at_r: float = 1.0
    partial_close_pct: float = 0.50
    be_trigger_r: float = 1.0
    be_trigger_pct_of_tp: float = 0.50
    partial_close_pct_of_tp: float = 0.80
    disable_trailing_after_partial: bool = False
    be_require_structure_candles: int = 1
    be_cushion_method: str = "cost_covered"
    be_cushion_buffer: float = 0.10
    trail_start_r: float = 1.5
    trail_method: str = "swing"
    trail_atr_buffer: float = 0.3
    trail_chandelier_mult: float = 2.5
    trail_timeframes: List[str] = field(default_factory=lambda: ["M1", "M5"])
    time_stop_no_progress_candles: int = 12
    time_stop_timeframe: str = "M5"


@dataclass
class TradeManagerConfig:
    scalp: TradeManagerTierConfig = field(default_factory=TradeManagerTierConfig)
    intraday: TradeManagerTierConfig = field(default_factory=lambda: TradeManagerTierConfig(
        partial_close_at_r=1.5, partial_close_pct=0.40,
        be_trigger_r=1.5, be_cushion_buffer=0.15,
        trail_start_r=2.0, trail_atr_buffer=0.5,
        trail_timeframes=["M15"],
        time_stop_no_progress_candles=10, time_stop_timeframe="M15"
    ))
    be_trigger_mode: str = "fvg"
    be_fvg_min_gap_atr_ratio: float = 0.10
    enable_dynamic_trailing: bool = False
    never_move_sl_before_r: float = 1.0
    sl_only_in_profit_direction: bool = True
    no_sl_modify_abnormal_spread: bool = True
    close_before_rollover: bool = True
    close_before_high_impact_news: bool = True


@dataclass
class ExecutionConfig:
    max_retry_attempts: int = 3
    retry_backoff_seconds: List[float] = field(default_factory=lambda: [0.5, 1.0, 2.0])
    max_slippage_points: int = 15
    verify_sl_tp_after_fill: bool = True
    use_limit_orders_for_pullback: bool = True
    pending_order_expiry_bars: int = 6
    magic_number_base: int = 202611
    magic_offsets: Dict[str, int] = field(default_factory=lambda: {
        "scalp_pullback": 1, "scalp_sweep": 2, "scalp_breakout": 3,
        "intraday_pullback": 11, "intraday_sweep": 12, "intraday_breakout": 13
    })


@dataclass
class GeminiConfig:
    model: str = "gemini-3.5-flash-lite"
    fallback_models: List[str] = field(default_factory=lambda: ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.7-flash"])
    supervise_trade_management: bool = False
    temperature: float = 0.1
    max_output_tokens: int = 1024
    min_confidence: int = 60
    timeout_seconds: int = 6


@dataclass
class CryptoFallbackConfig:
    enabled: bool = True
    symbols: List[str] = field(default_factory=lambda: ["BTCUSDm", "ETHUSDm"])
    trade_24_7: bool = True
    max_lot: float = 0.02
    max_spread: Dict[str, float] = field(default_factory=lambda: {"BTCUSDm": 35.0, "ETHUSDm": 3.5})
    contract_sizes: Dict[str, float] = field(default_factory=lambda: {"BTCUSDm": 1.0, "ETHUSDm": 1.0})


@dataclass
class CircuitBreakerConfig:
    kill_switch_drawdown_pct: float = 10.0
    stepdown_drawdown_pct: float = 2.0
    consecutive_loss_cooldown_seconds: float = 3600.0


@dataclass
class JournalConfig:
    db_path: str = "data/trading_desk.db"
    backup_dir: str = "backups/"
    daily_report_hour_utc: int = 22
    mae_mfe_tracking: bool = True
    export_csv_on_demand: bool = True


@dataclass
class TelegramConfig:
    dedup_cooldown_seconds: float = 300.0
    alert_on_entry: bool = True
    alert_on_partial: bool = True
    alert_on_be_move: bool = True
    alert_on_exit: bool = True
    alert_on_veto: bool = True
    alert_on_daily_summary: bool = True


@dataclass
class SessionAdaptiveConfig:
    enabled: bool = True
    gold_london: List[str] = field(default_factory=lambda: ["LIQUIDITY_SWEEP", "MTF_SCALP_PIPELINE", "TREND_PULLBACK"])
    gold_ny_overlap: List[str] = field(default_factory=lambda: ["MTF_SCALP_PIPELINE", "BREAKOUT_RETEST", "TREND_PULLBACK"])
    gold_asia: List[str] = field(default_factory=lambda: ["BREAKOUT_RETEST", "MTF_SCALP_PIPELINE", "FVG_MITIGATION"])
    crypto_asia: List[str] = field(default_factory=lambda: ["FVG_MITIGATION", "MTF_SCALP_PIPELINE", "BREAKOUT_RETEST"])
    crypto_ny_overlap: List[str] = field(default_factory=lambda: ["BREAKOUT_RETEST", "MTF_SCALP_PIPELINE", "LIQUIDITY_SWEEP"])
    crypto_london: List[str] = field(default_factory=lambda: ["MTF_SCALP_PIPELINE", "LIQUIDITY_SWEEP"])


@dataclass
class Config:
    symbol: str = "XAUUSDm"
    mode: str = "demo"
    poll_interval_seconds: float = 3.0
    log_level: str = "INFO"

    sessions: SessionsConfig = field(default_factory=SessionsConfig)
    spread: SpreadConfig = field(default_factory=SpreadConfig)
    news: NewsConfig = field(default_factory=NewsConfig)
    daily_limits: DailyLimitsConfig = field(default_factory=DailyLimitsConfig)
    regime: RegimeConfig = field(default_factory=RegimeConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    sl_tp: SLTPConfig = field(default_factory=SLTPConfig)
    sizing: SizingConfig = field(default_factory=SizingConfig)
    trade_manager: TradeManagerConfig = field(default_factory=TradeManagerConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    gemini: GeminiConfig = field(default_factory=GeminiConfig)
    crypto_fallback: CryptoFallbackConfig = field(default_factory=CryptoFallbackConfig)
    session_adaptive: SessionAdaptiveConfig = field(default_factory=SessionAdaptiveConfig)
    circuit_breaker: CircuitBreakerConfig = field(default_factory=CircuitBreakerConfig)
    journal: JournalConfig = field(default_factory=JournalConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    learning: LearningConfig = field(default_factory=LearningConfig)
    scalp_engine: ScalpEngineConfig = field(default_factory=ScalpEngineConfig)


def _build_tier(raw: dict) -> TradeManagerTierConfig:
    return TradeManagerTierConfig(
        partial_close_at_r=raw.get("partial_close_at_r", 1.0),
        partial_close_pct=raw.get("partial_close_pct", 0.50),
        be_trigger_r=raw.get("be_trigger_r", 1.0),
        be_trigger_pct_of_tp=float(raw.get("be_trigger_pct_of_tp", 0.50)),
        partial_close_pct_of_tp=float(raw.get("partial_close_pct_of_tp", 0.80)),
        disable_trailing_after_partial=bool(raw.get("disable_trailing_after_partial", False)),
        be_require_structure_candles=raw.get("be_require_structure_candles", 1),
        be_cushion_method=raw.get("be_cushion_method", "cost_covered"),
        be_cushion_buffer=raw.get("be_cushion_buffer", 0.10),
        trail_start_r=raw.get("trail_start_r", 1.5),
        trail_method=raw.get("trail_method", "swing"),
        trail_atr_buffer=raw.get("trail_atr_buffer", 0.3),
        trail_chandelier_mult=raw.get("trail_chandelier_mult", 2.5),
        trail_timeframes=raw.get("trail_timeframes", ["M1", "M5"]),
        time_stop_no_progress_candles=raw.get("time_stop_no_progress_candles", 12),
        time_stop_timeframe=raw.get("time_stop_timeframe", "M5"),
    )


def load_config(path: str = CONFIG_PATH) -> Config:
    """Loads config.yaml and returns a typed Config object."""
    if not os.path.exists(path):
        print(f"[CONFIG] Warning: {path} not found, using defaults.")
        return Config()

    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    cfg = Config()

    # General
    gen = raw.get("general", {})
    cfg.symbol = gen.get("symbol", cfg.symbol)
    cfg.mode = gen.get("mode", cfg.mode)
    cfg.poll_interval_seconds = float(gen.get("poll_interval_seconds", cfg.poll_interval_seconds))
    cfg.log_level = gen.get("log_level", cfg.log_level)

    # Sessions
    sess_raw = raw.get("sessions", {})
    windows = []
    for w in sess_raw.get("allowed", []):
        windows.append(SessionWindow(
            name=w["name"],
            start=_parse_time(w["start"]),
            end=_parse_time(w["end"]),
        ))
    cfg.sessions = SessionsConfig(
        allowed=windows,
        no_trade_friday_after_utc=_parse_time(sess_raw.get("no_trade_friday_after_utc", "20:00")),
        auto_flatten_friday_metals=bool(sess_raw.get("auto_flatten_friday_metals", True)),
        friday_flatten_time_utc=_parse_time(sess_raw.get("friday_flatten_time_utc", "21:30")),
        rollover_blackout_start_utc=_parse_time(sess_raw.get("rollover_blackout_start_utc", "21:45")),
        rollover_blackout_end_utc=_parse_time(sess_raw.get("rollover_blackout_end_utc", "22:15")),
    )

    # Spread
    sp = raw.get("spread", {})
    cfg.spread = SpreadConfig(**{k: sp[k] for k in sp if k in SpreadConfig.__dataclass_fields__})

    # News
    nw = raw.get("news", {})
    cfg.news = NewsConfig(**{k: nw[k] for k in nw if k in NewsConfig.__dataclass_fields__})

    # Learning
    lr = raw.get("learning", {})
    cfg.learning = LearningConfig(**{k: lr[k] for k in lr if k in LearningConfig.__dataclass_fields__})

    # Daily Limits
    dl = raw.get("daily_limits", {})
    cfg.daily_limits = DailyLimitsConfig(**{k: dl[k] for k in dl if k in DailyLimitsConfig.__dataclass_fields__})

    # Scalp Engine (Dynamic Virtual SL/TP)
    se = raw.get("scalp_engine", {})
    if se:
        cfg.scalp_engine = ScalpEngineConfig(**{k: se[k] for k in se if k in ScalpEngineConfig.__dataclass_fields__})

    # Regime
    rg = raw.get("regime", {})
    cfg.regime = RegimeConfig(**{k: rg[k] for k in rg if k in RegimeConfig.__dataclass_fields__})

    # Strategy
    st = raw.get("strategy", {})
    scalp_raw = st.get("scalp", {})
    intraday_raw = st.get("intraday", {})
    pullback_raw = st.get("pullback", {})
    sweep_raw = st.get("sweep", {})
    breakout_raw = st.get("breakout", {})
    cfg.strategy = StrategyConfig(
        min_confluences=st.get("min_confluences", 3),
        trade_htf_direction_only=st.get("trade_htf_direction_only", True),
        allowed_setups=st.get("allowed_setups", []),
        pullback_ema_periods=pullback_raw.get("ema_periods", [20]),
        pullback_rejection_body_ratio=pullback_raw.get("rejection_candle_body_ratio", 0.4),
        pullback_use_vwap=pullback_raw.get("use_vwap", True),
        sweep_lookback_bars=sweep_raw.get("lookback_bars", 20),
        sweep_min_pips=sweep_raw.get("min_sweep_pips", 0.30),
        sweep_require_displacement=sweep_raw.get("require_displacement", True),
        breakout_retest_tolerance_atr=breakout_raw.get("retest_tolerance_atr_mult", 0.3),
        breakout_min_hold_bars=breakout_raw.get("min_hold_bars", 2),
        scalp=SetupTimingConfig(**scalp_raw) if scalp_raw else SetupTimingConfig(),
        intraday=SetupTimingConfig(**intraday_raw) if intraday_raw else SetupTimingConfig(bias_tf="H1", setup_tf="M15", trigger_tf="M5"),
    )

    # SL/TP
    sltp = raw.get("sl_tp", {})
    cfg.sl_tp = SLTPConfig(**{k: sltp[k] for k in sltp if k in SLTPConfig.__dataclass_fields__})

    # Sizing
    sz = raw.get("sizing", {})
    cfg.sizing = SizingConfig(**{k: sz[k] for k in sz if k in SizingConfig.__dataclass_fields__})

    # Trade Manager
    tm = raw.get("trade_manager", {})
    cfg.trade_manager = TradeManagerConfig(
        scalp=_build_tier(tm.get("scalp", {})),
        intraday=_build_tier(tm.get("intraday", {})),
        be_trigger_mode=str(tm.get("be_trigger_mode", "fvg")),
        be_fvg_min_gap_atr_ratio=float(tm.get("be_fvg_min_gap_atr_ratio", 0.10)),
        enable_dynamic_trailing=bool(tm.get("enable_dynamic_trailing", False)),
        never_move_sl_before_r=tm.get("never_move_sl_before_r", 1.0),
        sl_only_in_profit_direction=tm.get("sl_only_in_profit_direction", True),
        no_sl_modify_abnormal_spread=tm.get("no_sl_modify_abnormal_spread", True),
        close_before_rollover=tm.get("close_before_rollover", True),
        close_before_high_impact_news=tm.get("close_before_high_impact_news", True),
    )

    # Execution
    ex = raw.get("execution", {})
    cfg.execution = ExecutionConfig(
        max_retry_attempts=ex.get("max_retry_attempts", 3),
        retry_backoff_seconds=ex.get("retry_backoff_seconds", [0.5, 1.0, 2.0]),
        max_slippage_points=ex.get("max_slippage_points", 15),
        verify_sl_tp_after_fill=ex.get("verify_sl_tp_after_fill", True),
        use_limit_orders_for_pullback=bool(ex.get("use_limit_orders_for_pullback", True)),
        pending_order_expiry_bars=int(ex.get("pending_order_expiry_bars", 6)),
        magic_number_base=ex.get("magic_number_base", 202611),
        magic_offsets=ex.get("magic_offsets", {}),
    )

    # Gemini
    gm = raw.get("gemini", {})
    cfg.gemini = GeminiConfig(**{k: gm[k] for k in gm if k in GeminiConfig.__dataclass_fields__})

    # Crypto Fallback
    cf = raw.get("crypto_fallback", {})
    if cf:
        cfg.crypto_fallback = CryptoFallbackConfig(
            enabled=cf.get("enabled", True),
            symbols=cf.get("symbols", ["BTCUSDm", "ETHUSDm"]),
            trade_24_7=cf.get("trade_24_7", True),
            max_lot=float(cf.get("max_lot", 0.02)),
            max_spread=cf.get("max_spread", {"BTCUSDm": 35.0, "ETHUSDm": 3.5}),
            contract_sizes=cf.get("contract_sizes", {"BTCUSDm": 1.0, "ETHUSDm": 1.0})
        )

    # Session-Adaptive Routing
    sa = raw.get("session_adaptive", {})
    if sa:
        cfg.session_adaptive = SessionAdaptiveConfig(
            enabled=sa.get("enabled", True),
            gold_london=sa.get("gold_london", ["LIQUIDITY_SWEEP", "MTF_SCALP_PIPELINE", "TREND_PULLBACK"]),
            gold_ny_overlap=sa.get("gold_ny_overlap", ["MTF_SCALP_PIPELINE", "BREAKOUT_RETEST", "TREND_PULLBACK"]),
            gold_asia=sa.get("gold_asia", ["BREAKOUT_RETEST", "MTF_SCALP_PIPELINE", "FVG_MITIGATION"]),
            crypto_asia=sa.get("crypto_asia", ["FVG_MITIGATION", "MTF_SCALP_PIPELINE", "BREAKOUT_RETEST"]),
            crypto_ny_overlap=sa.get("crypto_ny_overlap", ["BREAKOUT_RETEST", "MTF_SCALP_PIPELINE", "LIQUIDITY_SWEEP"]),
            crypto_london=sa.get("crypto_london", ["MTF_SCALP_PIPELINE", "LIQUIDITY_SWEEP"])
        )

    # Circuit Breaker
    cb = raw.get("circuit_breaker", {})
    cfg.circuit_breaker = CircuitBreakerConfig(**{k: cb[k] for k in cb if k in CircuitBreakerConfig.__dataclass_fields__})

    # Journal
    jn = raw.get("journal", {})
    cfg.journal = JournalConfig(**{k: jn[k] for k in jn if k in JournalConfig.__dataclass_fields__})

    # Telegram
    tg = raw.get("telegram", {})
    cfg.telegram = TelegramConfig(**{k: tg[k] for k in tg if k in TelegramConfig.__dataclass_fields__})

    return cfg


# ---------------------------------------------------------------------------
# Module-level singleton — import this everywhere: `from app.config import cfg`
# ---------------------------------------------------------------------------
cfg = load_config()
