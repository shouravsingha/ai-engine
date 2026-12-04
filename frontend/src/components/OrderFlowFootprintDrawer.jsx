import React, { useState, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { 
  X, 
  BarChart3, 
  RefreshCw, 
  ArrowUpRight, 
  ArrowDownRight, 
  ShieldCheck, 
  Sparkles,
  Layers,
  Activity
} from 'lucide-react';
import { sound } from '../utils/audio';

export default function OrderFlowFootprintDrawer({ isOpen, onClose }) {
  const [symbol, setSymbol] = useState('BTCUSDm');
  const [timeframe, setTimeframe] = useState('M5');
  const [footprintData, setFootprintData] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const fetchFootprint = async () => {
    try {
      setIsLoading(true);
      const res = await fetch(`/api/orderflow/footprint?symbol=${symbol}&timeframe=${timeframe}&bars=6`);
      if (res.ok) {
        const data = await res.json();
        setFootprintData(data);
      }
    } catch (err) {
      console.error("Footprint fetch error:", err);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      fetchFootprint();
    }
  }, [isOpen, symbol, timeframe]);

  useEffect(() => {
    if (!isOpen || !autoRefresh) return;
    const interval = setInterval(fetchFootprint, 3500);
    return () => clearInterval(interval);
  }, [isOpen, autoRefresh, symbol, timeframe]);

  const summary = footprintData?.summary || {};
  const bars = footprintData?.footprint_bars || [];

  return (
    <AnimatePresence>
      {isOpen && (
        <>
          {/* Backdrop */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => {
              sound.playTick();
              onClose();
            }}
            className="fixed inset-0 bg-black/60 backdrop-blur-sm z-40"
          />

          {/* Drawer Container */}
          <motion.aside
            initial={{ x: '100%' }}
            animate={{ x: 0 }}
            exit={{ x: '100%' }}
            transition={{ type: 'spring', damping: 26, stiffness: 260 }}
            className="fixed top-0 right-0 w-full max-w-2xl h-full bg-[#0c0e16]/95 border-l border-white/[0.08] backdrop-blur-2xl shadow-2xl z-50 flex flex-col select-none"
          >
            {/* Header */}
            <div className="h-16 border-b border-white/[0.07] px-6 flex items-center justify-between">
              <div className="flex items-center space-x-3">
                <div className="p-2 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-400">
                  <BarChart3 className="w-5 h-5" />
                </div>
                <div>
                  <div className="flex items-center space-x-2">
                    <span className="font-bold text-sm tracking-wide text-white">
                      Live Order Flow Footprint
                    </span>
                    <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                      Realtime
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-400">
                    Bid x Ask Volume Ladder • Delta • Point of Control (POC)
                  </p>
                </div>
              </div>

              {/* Controls */}
              <div className="flex items-center space-x-2">
                <button
                  onClick={() => {
                    sound.playTick();
                    fetchFootprint();
                  }}
                  disabled={isLoading}
                  className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.08] transition-colors"
                  title="Refresh Footprint"
                >
                  <RefreshCw className={`w-4 h-4 ${isLoading ? 'animate-spin text-emerald-400' : ''}`} />
                </button>
                <button
                  onClick={() => {
                    sound.playTick();
                    onClose();
                  }}
                  className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.08] transition-colors"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            {/* Symbol & Timeframe Selector Bar */}
            <div className="px-6 py-3 border-b border-white/[0.05] bg-black/20 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center space-x-1.5">
                {['BTCUSDm', 'XAUUSDm', 'ETHUSDm'].map((s) => (
                  <button
                    key={s}
                    onClick={() => {
                      sound.playTick();
                      setSymbol(s);
                    }}
                    className={`px-2.5 py-1 rounded text-xs font-mono font-medium transition-all ${
                      symbol === s
                        ? 'bg-blue-500/20 text-blue-300 border border-blue-500/40 shadow-sm'
                        : 'text-slate-400 hover:text-slate-200 hover:bg-white/[0.04]'
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>

              <div className="flex items-center space-x-1.5">
                {['M1', 'M5', 'M15'].map((tf) => (
                  <button
                    key={tf}
                    onClick={() => {
                      sound.playTick();
                      setTimeframe(tf);
                    }}
                    className={`px-2.5 py-1 rounded text-xs font-mono font-medium transition-all ${
                      timeframe === tf
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shadow-sm'
                        : 'text-slate-400 hover:text-slate-200 hover:bg-white/[0.04]'
                    }`}
                  >
                    {tf}
                  </button>
                ))}
              </div>
            </div>

            {/* Main Content Area */}
            <div className="flex-1 overflow-y-auto p-6 space-y-5">
              {/* Institutional Order Flow Metrics Cards */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {/* Bias Card */}
                <div className="p-3 rounded-xl bg-white/[0.03] border border-white/[0.07]">
                  <div className="text-[10px] font-mono text-slate-400 uppercase tracking-wider mb-1">
                    Order Flow Bias
                  </div>
                  <div className={`text-base font-bold font-mono ${
                    summary.bias === 'BUY' ? 'text-emerald-400' : (summary.bias === 'SELL' ? 'text-rose-400' : 'text-slate-300')
                  }`}>
                    {summary.bias || 'NEUTRAL'}
                  </div>
                </div>

                {/* Net Bar Delta */}
                <div className="p-3 rounded-xl bg-white/[0.03] border border-white/[0.07]">
                  <div className="text-[10px] font-mono text-slate-400 uppercase tracking-wider mb-1">
                    Latest Bar Delta
                  </div>
                  <div className={`text-base font-bold font-mono ${
                    (summary.delta || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                  }`}>
                    {(summary.delta || 0) >= 0 ? `+${summary.delta}` : summary.delta}
                  </div>
                </div>

                {/* Cumulative Volume Delta (CVD) */}
                <div className="p-3 rounded-xl bg-white/[0.03] border border-white/[0.07]">
                  <div className="text-[10px] font-mono text-slate-400 uppercase tracking-wider mb-1">
                    CVD Momentum
                  </div>
                  <div className={`text-base font-bold font-mono ${
                    (summary.cvd || 0) >= 0 ? 'text-cyan-400' : 'text-amber-400'
                  }`}>
                    {(summary.cvd || 0) >= 0 ? `+${summary.cvd}` : summary.cvd}
                  </div>
                </div>

                {/* Absorption State */}
                <div className="p-3 rounded-xl bg-white/[0.03] border border-white/[0.07]">
                  <div className="text-[10px] font-mono text-slate-400 uppercase tracking-wider mb-1">
                    Whale Defense
                  </div>
                  <div className="text-xs font-semibold text-purple-300 truncate">
                    {summary.absorption === 'BULLISH_ABSORPTION' ? 'Bull Absorption' : 
                     (summary.absorption === 'BEARISH_ABSORPTION' ? 'Bear Absorption' : 'Normal')}
                  </div>
                </div>
              </div>

              {/* Order Flow Confluences Banner */}
              {summary.confluences && summary.confluences.length > 0 && (
                <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/20 text-xs text-emerald-300 space-y-1">
                  <div className="font-bold uppercase tracking-wider flex items-center space-x-1.5 text-[10px]">
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>Active Institutional Signals</span>
                  </div>
                  <div className="space-y-0.5 text-slate-300 font-mono text-[11px]">
                    {summary.confluences.map((c, i) => (
                      <div key={i} className="flex items-center space-x-1.5">
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                        <span>{c}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Footprint Bars Visual Matrix */}
              <div className="space-y-4">
                <div className="flex items-center justify-between text-xs font-semibold text-slate-300">
                  <div className="flex items-center space-x-1.5">
                    <Layers className="w-4 h-4 text-emerald-400" />
                    <span>Recent Candle Footprint Ladders</span>
                  </div>
                  <div className="flex items-center space-x-3 text-[11px] font-mono text-slate-400">
                    <span className="flex items-center space-x-1">
                      <span className="w-2 h-2 rounded bg-amber-400" />
                      <span>★ POC</span>
                    </span>
                    <span className="flex items-center space-x-1">
                      <span className="w-2 h-2 rounded bg-emerald-500/40" />
                      <span>Buy Imbalance</span>
                    </span>
                    <span className="flex items-center space-x-1">
                      <span className="w-2 h-2 rounded bg-rose-500/40" />
                      <span>Sell Imbalance</span>
                    </span>
                  </div>
                </div>

                {/* Footprint Grid */}
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {bars.map((bar, bIdx) => (
                    <div
                      key={bIdx}
                      className="p-3.5 rounded-xl bg-white/[0.02] border border-white/[0.08] hover:border-white/[0.15] transition-all flex flex-col justify-between"
                    >
                      {/* Bar Summary Header */}
                      <div className="flex items-center justify-between border-b border-white/[0.06] pb-2 mb-2">
                        <div className="flex items-center space-x-1.5">
                          <span className={`w-2 h-2 rounded-full ${bar.bar_type === 'BULL' ? 'bg-emerald-400' : 'bg-rose-400'}`} />
                          <span className="text-xs font-mono font-bold text-white">
                            {bar.bar_type}
                          </span>
                        </div>
                        <div className="text-[11px] font-mono text-slate-400">
                          Vol: <span className="text-slate-200">{bar.volume}</span>
                        </div>
                        <div className={`text-xs font-mono font-bold ${bar.delta >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          Δ {bar.delta >= 0 ? `+${bar.delta}` : bar.delta}
                        </div>
                      </div>

                      {/* Footprint Price Rows Ladder */}
                      <div className="space-y-1 font-mono text-[11px]">
                        {bar.levels && bar.levels.slice().reverse().map((lvl, lIdx) => (
                          <div
                            key={lIdx}
                            className={`flex items-center justify-between px-2 py-0.5 rounded transition-colors ${
                              lvl.is_poc
                                ? 'bg-amber-400/20 border border-amber-400/60 font-bold'
                                : (lvl.imbalance === 'BUY'
                                    ? 'bg-emerald-500/15 text-emerald-200'
                                    : (lvl.imbalance === 'SELL' ? 'bg-rose-500/15 text-rose-200' : 'hover:bg-white/[0.04] text-slate-300'))
                            }`}
                          >
                            {/* Bid Volume (Left) */}
                            <span className={`w-12 text-left ${lvl.imbalance === 'SELL' ? 'text-rose-400 font-bold' : 'text-slate-400'}`}>
                              {lvl.bid}
                            </span>

                            {/* Center Price */}
                            <span className={`text-center font-semibold ${lvl.is_poc ? 'text-amber-300' : 'text-slate-200'}`}>
                              {lvl.is_poc ? `★ ${lvl.price}` : lvl.price}
                            </span>

                            {/* Ask Volume (Right) */}
                            <span className={`w-12 text-right ${lvl.imbalance === 'BUY' ? 'text-emerald-400 font-bold' : 'text-slate-400'}`}>
                              {lvl.ask}
                            </span>
                          </div>
                        ))}
                      </div>

                      {/* Bar Footer */}
                      <div className="mt-2 pt-2 border-t border-white/[0.06] flex items-center justify-between text-[10px] font-mono text-slate-400">
                        <span>POC: <strong className="text-amber-300">{bar.poc}</strong></span>
                        <span>CVD: <strong className="text-cyan-300">{bar.cvd}</strong></span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
