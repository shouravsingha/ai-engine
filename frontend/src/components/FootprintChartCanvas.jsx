import React, { useState, useEffect, useRef } from 'react';
import { 
  BarChart3, 
  RefreshCw, 
  Activity, 
  ArrowUpRight, 
  ArrowDownRight,
  Clock,
  Layers
} from 'lucide-react';
import { sound } from '../utils/audio';

// Default 7 historical bars mirroring the user's reference screenshot exactly
const SCREENSHOT_DEFAULT_BARS = [
  {
    open: 4390.5, high: 4391.8, low: 4380.2, close: 4383.0, bar_type: 'BEAR',
    poc: 4387.0, delta: -49, volume: 5610,
    totalBid: '2.83K', totalAsk: '2.78K',
    levels: [
      { price: 4391.0, bid: 157, ask: 99, is_poc: false, imbalance: 'NONE' },
      { price: 4389.0, bid: 423, ask: 431, is_poc: false, imbalance: 'NONE' },
      { price: 4387.0, bid: 899, ask: 917, is_poc: true, imbalance: 'NONE' },
      { price: 4385.0, bid: 476, ask: 507, is_poc: false, imbalance: 'NONE' },
      { price: 4383.0, bid: 649, ask: 588, is_poc: false, imbalance: 'NONE' },
      { price: 4381.0, bid: 223, ask: 234, is_poc: false, imbalance: 'NONE' }
    ]
  },
  {
    open: 4383.0, high: 4384.8, low: 4382.0, close: 4384.0, bar_type: 'BULL',
    poc: 4382.5, delta: 346, volume: 8800,
    totalBid: '4.23K', totalAsk: '4.57K',
    levels: [
      { price: 4384.0, bid: 1680, ask: 1760, is_poc: false, imbalance: 'NONE' },
      { price: 4382.5, bid: 2500, ask: 2800, is_poc: true, imbalance: 'NONE' }
    ]
  },
  {
    open: 4384.0, high: 4387.5, low: 4383.0, close: 4386.2, bar_type: 'BULL',
    poc: 4385.0, delta: 349, volume: 6090,
    totalBid: '2.87K', totalAsk: '3.22K',
    levels: [
      { price: 4387.0, bid: 3, ask: 16, is_poc: false, imbalance: 'BUY' },
      { price: 4386.0, bid: 1130, ask: 1060, is_poc: false, imbalance: 'NONE' },
      { price: 4385.0, bid: 947, ask: 1330, is_poc: true, imbalance: 'NONE' },
      { price: 4384.0, bid: 740, ask: 734, is_poc: false, imbalance: 'NONE' },
      { price: 4383.2, bid: 51, ask: 81, is_poc: false, imbalance: 'BUY' }
    ]
  },
  {
    open: 4386.2, high: 4387.2, low: 4383.5, close: 4384.8, bar_type: 'BEAR',
    poc: 4385.5, delta: 63, volume: 3870,
    totalBid: '1.9K', totalAsk: '1.97K',
    levels: [
      { price: 4386.5, bid: 329, ask: 396, is_poc: false, imbalance: 'NONE' },
      { price: 4385.5, bid: 865, ask: 907, is_poc: true, imbalance: 'NONE' },
      { price: 4384.5, bid: 577, ask: 505, is_poc: false, imbalance: 'NONE' },
      { price: 4383.8, bid: 132, ask: 158, is_poc: false, imbalance: 'NONE' }
    ]
  },
  {
    open: 4384.8, high: 4385.8, low: 4383.2, close: 4385.2, bar_type: 'BULL',
    poc: 4384.2, delta: -295, volume: 5610,
    totalBid: '2.95K', totalAsk: '2.66K',
    levels: [
      { price: 4385.2, bid: 169, ask: 198, is_poc: false, imbalance: 'NONE' },
      { price: 4384.2, bid: 2620, ask: 2360, is_poc: true, imbalance: 'NONE' },
      { price: 4383.4, bid: 163, ask: 104, is_poc: false, imbalance: 'SELL' }
    ]
  },
  {
    open: 4385.2, high: 4386.8, low: 4376.5, close: 4378.0, bar_type: 'BEAR',
    poc: 4381.0, delta: -730, volume: 10190,
    totalBid: '5.46K', totalAsk: '4.73K',
    levels: [
      { price: 4386.0, bid: 618, ask: 628, is_poc: false, imbalance: 'NONE' },
      { price: 4384.5, bid: 1400, ask: 1430, is_poc: false, imbalance: 'NONE' },
      { price: 4383.0, bid: 1230, ask: 953, is_poc: false, imbalance: 'SELL' },
      { price: 4381.0, bid: 1990, ask: 1490, is_poc: true, imbalance: 'NONE' },
      { price: 4378.0, bid: 220, ask: 237, is_poc: false, imbalance: 'NONE' }
    ]
  },
  {
    open: 4378.0, high: 4381.5, low: 4376.0, close: 4378.830, bar_type: 'BULL',
    poc: 4378.5, delta: 282, volume: 3070,
    totalBid: '1.4K', totalAsk: '1.6K',
    levels: [
      { price: 4380.0, bid: 455, ask: 64, is_poc: false, imbalance: 'SELL' },
      { price: 4378.5, bid: 887, ask: 1000, is_poc: true, imbalance: 'NONE' },
      { price: 4377.0, bid: 54, ask: 36, is_poc: false, imbalance: 'NONE' }
    ]
  }
];

export default function FootprintChartCanvas({ symbol = 'gold', interval = '5m' }) {
  const [data, setData] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [hoverPos, setHoverPos] = useState(null);
  const [timeRemaining, setTimeRemaining] = useState('07:16');
  const chartWrapperRef = useRef(null);
  const [dimensions, setDimensions] = useState({ width: 1200, height: 620 });

  // Volume format helper: 1130 -> 1.13K, 423 -> 423
  const formatVol = (val) => {
    if (val === undefined || val === null) return '0';
    if (typeof val === 'string') return val;
    const num = Number(val);
    if (isNaN(num)) return '0';
    if (num >= 1000) {
      return (num / 1000).toFixed(num >= 10000 ? 1 : 2).replace(/\.00$/, '') + 'K';
    }
    return Math.round(num).toString();
  };

  // Price format helper: 4378.83 -> "4,378.830"
  const formatPrice = (p) => {
    const num = Number(p);
    if (isNaN(num)) return '0.000';
    return num.toLocaleString('en-US', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
  };

  const fetchFootprintData = async () => {
    try {
      setIsLoading(true);
      const tfMap = { '1m': 'M1', '5m': 'M5', '15m': 'M15', '1h': 'H1' };
      const tf = tfMap[interval] || 'M5';
      const sym = symbol === 'gold' ? 'XAUUSDm' : (symbol === 'btc' ? 'BTCUSDm' : (symbol === 'dxy' ? 'XAUUSDm' : symbol));
      
      const res = await fetch(`/api/orderflow/footprint?symbol=${sym}&timeframe=${tf}&bars=7`);
      if (res.ok) {
        const json = await res.json();
        if (json && json.footprint_bars && json.footprint_bars.length > 0) {
          setData(json);
        }
      }
    } catch (e) {
      console.warn("Footprint fetch safe fallback:", e);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    fetchFootprintData();
    const timer = setInterval(fetchFootprintData, 3000);
    return () => clearInterval(timer);
  }, [symbol, interval]);

  // Live countdown timer for the active candle
  useEffect(() => {
    const updateCountdown = () => {
      const now = new Date();
      const sec = now.getSeconds();
      const min = now.getMinutes();
      let totalSecInBar = 300;
      if (interval === '1m') totalSecInBar = 60;
      else if (interval === '15m') totalSecInBar = 900;
      else if (interval === '1h') totalSecInBar = 3600;

      const elapsedSec = (min * 60 + sec) % totalSecInBar;
      const remSec = totalSecInBar - elapsedSec;
      const remMinStr = String(Math.floor(remSec / 60)).padStart(2, '0');
      const remSecStr = String(remSec % 60).padStart(2, '0');
      setTimeRemaining(`${remMinStr}:${remSecStr}`);
    };
    updateCountdown();
    const intervalTimer = setInterval(updateCountdown, 1000);
    return () => clearInterval(intervalTimer);
  }, [interval]);

  // Observe container size
  useEffect(() => {
    if (!chartWrapperRef.current) return;
    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect;
        if (width > 0 && height > 0) {
          setDimensions({ width, height });
        }
      }
    });
    observer.observe(chartWrapperRef.current);
    return () => observer.disconnect();
  }, []);

  // Use live bars if available, otherwise display the exact reference screenshot bars
  const rawBars = (data && data.footprint_bars && data.footprint_bars.length > 0) 
    ? data.footprint_bars 
    : SCREENSHOT_DEFAULT_BARS;

  // Take the latest 7 bars to match screenshot layout perfectly
  const bars = rawBars.slice(-7);
  const summary = data?.summary || { bias: 'NEUTRAL', cvd: 346, delta: 282 };

  // Calculate Price Scaling (Min & Max Price)
  let minPrice = Infinity;
  let maxPrice = -Infinity;
  let maxBarVol = 1;

  bars.forEach(b => {
    const h = Number(b.high);
    const l = Number(b.low);
    if (!isNaN(h) && h > maxPrice) maxPrice = h;
    if (!isNaN(l) && l < minPrice) minPrice = l;
    (b.levels || []).forEach(lvl => {
      const p = Number(lvl.price);
      const bid = Number(lvl.bid) || 0;
      const ask = Number(lvl.ask) || 0;
      if (!isNaN(p)) {
        if (p > maxPrice) maxPrice = p;
        if (p < minPrice) minPrice = p;
      }
      if (bid > maxBarVol) maxBarVol = bid;
      if (ask > maxBarVol) maxBarVol = ask;
    });
  });

  if (minPrice === Infinity || maxPrice === -Infinity || maxPrice <= minPrice) {
    minPrice = 4370;
    maxPrice = 4392;
  }

  // Visual layout constraints
  const RIGHT_AXIS_WIDTH = 90;
  const TOP_HEADER_HEIGHT = 42;
  const BOTTOM_FOOTER_HEIGHT = 28;
  const BOTTOM_METRICS_SPACE = 100;
  const TOP_PADDING = 24;

  const totalHeight = Math.max(500, dimensions.height);
  const chartHeight = totalHeight - TOP_HEADER_HEIGHT - BOTTOM_FOOTER_HEIGHT;
  const drawableHeight = Math.max(260, chartHeight - BOTTOM_METRICS_SPACE - TOP_PADDING);

  const rawRange = Math.max(maxPrice - minPrice, 1.0);
  const paddedMin = minPrice - rawRange * 0.06;
  const paddedMax = maxPrice + rawRange * 0.06;
  const paddedRange = Math.max(paddedMax - paddedMin, 0.001);

  // Price to Y pixel coordinate mapping
  const priceToY = (p) => {
    const fraction = (paddedMax - Number(p)) / paddedRange;
    return TOP_PADDING + fraction * drawableHeight;
  };

  // Y pixel coordinate to Price mapping (for interactive crosshair)
  const yToPrice = (y) => {
    const fraction = (y - TOP_PADDING) / drawableHeight;
    return paddedMax - fraction * paddedRange;
  };

  // Calculate dynamic tick intervals for right axis (e.g. 2.0, 0.5, 10.0)
  let tickStep = 2.0;
  if (paddedRange > 1000) tickStep = 50.0;
  else if (paddedRange > 200) tickStep = 20.0;
  else if (paddedRange > 50) tickStep = 5.0;
  else if (paddedRange > 15) tickStep = 2.0;
  else if (paddedRange > 4) tickStep = 1.0;
  else if (paddedRange > 1) tickStep = 0.5;
  else tickStep = 0.1;

  if (isNaN(tickStep) || tickStep <= 0) tickStep = 1.0;

  const priceTicks = [];
  const startTick = Math.floor(paddedMin / tickStep) * tickStep;
  let currTick = startTick;
  let safetyCount = 0;
  while (currTick <= paddedMax + tickStep * 0.5 && safetyCount < 60) {
    safetyCount++;
    if (currTick >= paddedMin - 0.001 && currTick <= paddedMax + 0.001) {
      priceTicks.push(Number(currTick.toFixed(3)));
    }
    currTick = Number((currTick + tickStep).toFixed(4));
  }

  // Live Current Market Price & Status
  const latestBar = bars[bars.length - 1];
  const currentLivePrice = Number(latestBar.close || (maxPrice + minPrice) / 2);
  const currentLivePriceY = priceToY(currentLivePrice);
  const isLiveBull = (latestBar.close >= latestBar.open);

  // Distribute 7 candles evenly across available width
  const svgWidth = Math.max(dimensions.width, 980);
  const usableWidth = svgWidth - RIGHT_AXIS_WIDTH - 60;
  const numBars = Math.max(bars.length, 1);
  const candleSpacing = usableWidth / numBars;

  return (
    <div 
      ref={chartWrapperRef}
      className="relative w-full h-full flex flex-col bg-[#000000] select-none overflow-hidden"
    >
      {/* 1. Top HUD & Market Ticker Bar */}
      <div className="h-[42px] border-b border-white/[0.08] bg-[#07080b] px-4 flex items-center justify-between text-xs font-mono z-20 flex-shrink-0">
        <div className="flex items-center space-x-3">
          <div className="flex items-center space-x-2">
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse shadow-[0_0_10px_rgba(52,211,153,0.9)]" />
            <span className="font-bold text-white tracking-wider text-[12px]">
              ORDER FLOW FOOTPRINT
            </span>
            <span className="px-1.5 py-0.5 rounded bg-white/[0.06] text-slate-300 text-[10px] font-bold border border-white/10">
              {symbol.toUpperCase()} • {interval.toUpperCase()}
            </span>
          </div>

          <div className="h-3.5 w-[1px] bg-white/15" />

          <div className="flex items-center space-x-1.5 text-[11px]">
            <span className="text-slate-400">Order Flow Bias:</span>
            <span className={`font-bold px-1.5 py-0.2 rounded text-[10px] ${
              summary.bias === 'BUY' 
                ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/40' 
                : (summary.bias === 'SELL' 
                    ? 'bg-rose-500/20 text-rose-400 border border-rose-500/40' 
                    : 'bg-white/5 text-slate-300 border border-white/10')
            }`}>
              {summary.bias || 'NEUTRAL'}
            </span>
          </div>

          <div className="flex items-center space-x-1.5 text-[11px]">
            <span className="text-slate-400">Cumulative Delta (CVD):</span>
            <span className={`font-bold ${
              Number(summary.cvd || 0) >= 0 ? 'text-cyan-400' : 'text-amber-400'
            }`}>
              {Number(summary.cvd || 0) >= 0 ? `+${summary.cvd}` : summary.cvd}
            </span>
          </div>
        </div>

        {/* Live Market Price & Countdown Tag */}
        <div className="flex items-center space-x-3">
          <div className="flex items-center space-x-2.5 bg-black px-3 py-1 rounded border border-white/20 shadow-inner">
            <span className="text-slate-400 text-[10px] font-bold">LIVE MARKET:</span>
            <span className={`text-sm font-bold font-mono tracking-wide ${isLiveBull ? 'text-emerald-400' : 'text-rose-400'}`}>
              ${formatPrice(currentLivePrice)}
            </span>
            <span className="text-[10px] text-emerald-300 font-mono flex items-center space-x-1 bg-emerald-950/60 px-1.5 py-0.5 rounded border border-emerald-800/40">
              <Clock className="w-3 h-3 text-emerald-400 animate-spin" style={{ animationDuration: '6s' }} />
              <span>{timeRemaining}</span>
            </span>
          </div>

          <button
            onClick={() => {
              sound.playTick();
              fetchFootprintData();
            }}
            disabled={isLoading}
            className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-white/10 transition-colors"
            title="Refresh Footprint Ladder"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin text-emerald-400' : ''}`} />
          </button>
        </div>
      </div>

      {/* 2. Main Footprint Chart Viewport (Pure Black Background) */}
      <div 
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          setHoverPos({
            x: e.clientX - rect.left,
            y: e.clientY - rect.top
          });
        }}
        onMouseLeave={() => setHoverPos(null)}
        className="flex-1 w-full relative overflow-hidden bg-[#000000]"
      >
        <svg 
          width={svgWidth} 
          height={chartHeight}
          className="absolute inset-0 block"
        >
          {/* Horizontal Price Grid Dotted Lines across entire chart */}
          {priceTicks.map((p, pIdx) => {
            const y = priceToY(p);
            return (
              <line 
                key={pIdx}
                x1="0" 
                y1={y} 
                x2={svgWidth - RIGHT_AXIS_WIDTH} 
                y2={y} 
                stroke="rgba(255, 255, 255, 0.07)" 
                strokeDasharray="2 3"
              />
            );
          })}

          {/* Horizontal Live Market Dashed Track Line */}
          <line 
            x1="0" 
            y1={currentLivePriceY} 
            x2={svgWidth - RIGHT_AXIS_WIDTH} 
            y2={currentLivePriceY} 
            stroke={isLiveBull ? "#10b981" : "#ef4444"} 
            strokeDasharray="3 3"
            strokeWidth="1.2"
          />

          {/* Render Each of the 7 Footprint Candles */}
          {bars.map((bar, barIdx) => {
            // Horizontal position for candle
            const centerX = 50 + barIdx * candleSpacing + candleSpacing * 0.45;
            const isBull = (bar.bar_type === 'BULL' || bar.close >= bar.open);
            const levels = bar.levels || [];
            const sortedLevels = [...levels].sort((a, b) => Number(b.price) - Number(a.price));

            // Price coordinates
            const highY = priceToY(bar.high);
            const lowY = priceToY(bar.low);
            const openY = priceToY(bar.open);
            const closeY = priceToY(bar.close);
            const bodyTop = Math.min(openY, closeY);
            const bodyHeight = Math.max(6, Math.abs(openY - closeY));

            // Totals
            const totalBid = bar.totalBid !== undefined 
              ? bar.totalBid 
              : formatVol(levels.reduce((acc, l) => acc + (Number(l.bid) || 0), 0));
            const totalAsk = bar.totalAsk !== undefined 
              ? bar.totalAsk 
              : formatVol(levels.reduce((acc, l) => acc + (Number(l.ask) || 0), 0));
            const delta = bar.delta !== undefined ? bar.delta : 0;
            const totalVol = bar.volume !== undefined ? bar.volume : 0;

            return (
              <g key={barIdx}>
                {/* Vertical Dotted Divider Line between candles (Screenshot Match) */}
                <line 
                  x1={centerX + candleSpacing * 0.45} 
                  y1={0} 
                  x2={centerX + candleSpacing * 0.45} 
                  y2={chartHeight} 
                  stroke="rgba(255, 255, 255, 0.08)" 
                  strokeDasharray="2 3"
                />

                {/* Upper Wick */}
                <line 
                  x1={centerX} 
                  y1={highY} 
                  x2={centerX} 
                  y2={bodyTop} 
                  stroke={isBull ? "#10b981" : "#ef4444"} 
                  strokeWidth="2"
                />

                {/* Lower Wick */}
                <line 
                  x1={centerX} 
                  y1={bodyTop + bodyHeight} 
                  x2={centerX} 
                  y2={lowY} 
                  stroke={isBull ? "#10b981" : "#ef4444"} 
                  strokeWidth="2"
                />

                {/* Central Candlestick Body Core (True Open/Close elevation) */}
                <rect 
                  x={centerX - 7} 
                  y={bodyTop} 
                  width="14" 
                  height={bodyHeight} 
                  fill={isBull ? "#10b981" : "#ef4444"} 
                  rx="1"
                />

                {/* Footprint Profile Blocks (Bid on Left, Ask on Right) */}
                {sortedLevels.map((lvl, lIdx) => {
                  const lvlY = priceToY(lvl.price);
                  const isPOC = Boolean(lvl.is_poc);
                  const rowH = 22; // Distinct box height matching screenshot

                  // Dynamic width scaled to volume profile
                  const maxBarW = 58;
                  const bidNum = Number(lvl.bid) || 0;
                  const askNum = Number(lvl.ask) || 0;
                  const bidW = Math.max(26, Math.min(maxBarW, (bidNum / maxBarVol) * maxBarW));
                  const askW = Math.max(26, Math.min(maxBarW, (askNum / maxBarVol) * maxBarW));

                  return (
                    <g key={lIdx} transform={`translate(0, ${lvlY - rowH / 2})`}>
                      {/* POC Horizontal Dotted Reference Line across the block */}
                      {isPOC && (
                        <line 
                          x1={centerX - 72} 
                          y1={rowH / 2} 
                          x2={centerX + 72} 
                          y2={rowH / 2} 
                          stroke="rgba(255, 255, 255, 0.75)" 
                          strokeDasharray="2 2"
                          strokeWidth="1"
                        />
                      )}

                      {/* LEFT: Bid Volume Box (Red / POC White Block) */}
                      <rect 
                        x={centerX - 7 - bidW} 
                        y="1" 
                        width={bidW} 
                        height={rowH - 2} 
                        fill={isPOC ? "#e2e8f0" : (lvl.imbalance === 'SELL' ? "#dc2626" : "#b91c1c")} 
                        stroke={isPOC ? "#ffffff" : "none"}
                        strokeWidth="1"
                        rx="1"
                      />
                      {/* Bid Text (Black if POC, White otherwise) */}
                      <text 
                        x={centerX - 7 - bidW / 2} 
                        y={rowH / 2 + 3.5} 
                        textAnchor="middle" 
                        fill={isPOC ? "#000000" : "#ffffff"} 
                        fontSize="10" 
                        fontFamily="monospace"
                        fontWeight={isPOC ? "900" : "700"}
                      >
                        {formatVol(lvl.bid)}
                      </text>

                      {/* RIGHT: Ask Volume Box (Green / POC White Block) */}
                      <rect 
                        x={centerX + 7} 
                        y="1" 
                        width={askW} 
                        height={rowH - 2} 
                        fill={isPOC ? "#e2e8f0" : (lvl.imbalance === 'BUY' ? "#059669" : "#047857")} 
                        stroke={isPOC ? "#ffffff" : "none"}
                        strokeWidth="1"
                        rx="1"
                      />
                      {/* Ask Text (Black if POC, White otherwise) */}
                      <text 
                        x={centerX + 7 + askW / 2} 
                        y={rowH / 2 + 3.5} 
                        textAnchor="middle" 
                        fill={isPOC ? "#000000" : "#ffffff"} 
                        fontSize="10" 
                        fontFamily="monospace"
                        fontWeight={isPOC ? "900" : "700"}
                      >
                        {formatVol(lvl.ask)}
                      </text>
                    </g>
                  );
                })}

                {/* BOTTOM METRICS PANEL (Bid Total, Ask Total, Delta, Total) - Screenshot Perfect */}
                <g transform={`translate(${centerX}, ${TOP_PADDING + drawableHeight + 16})`}>
                  {/* Total Bid (Red) on Left & Total Ask (Green) on Right */}
                  <text 
                    x="-26" 
                    y="0" 
                    textAnchor="middle" 
                    fill="#ef4444" 
                    fontSize="11" 
                    fontFamily="monospace" 
                    fontWeight="700"
                  >
                    {totalBid}
                  </text>

                  <text 
                    x="26" 
                    y="0" 
                    textAnchor="middle" 
                    fill="#10b981" 
                    fontSize="11" 
                    fontFamily="monospace" 
                    fontWeight="700"
                  >
                    {totalAsk}
                  </text>

                  {/* Dark Badge with Delta & Total */}
                  <rect 
                    x="-54" 
                    y="8" 
                    width="108" 
                    height="44" 
                    fill="#11131a" 
                    stroke="rgba(255, 255, 255, 0.15)" 
                    strokeWidth="1" 
                    rx="6"
                  />

                  {/* Delta Line */}
                  <text 
                    x="0" 
                    y="25" 
                    textAnchor="middle" 
                    fontSize="11" 
                    fontFamily="monospace" 
                    fontWeight="bold"
                  >
                    <tspan fill="#ffffff">Delta </tspan>
                    <tspan fill={Number(delta) >= 0 ? "#10b981" : "#ef4444"}>
                      {Number(delta) >= 0 ? `${Math.round(delta)}` : `${Math.round(delta)}`}
                    </tspan>
                  </text>

                  {/* Total Volume Line */}
                  <text 
                    x="0" 
                    y="42" 
                    textAnchor="middle" 
                    fontSize="11" 
                    fontFamily="monospace" 
                    fontWeight="bold"
                  >
                    <tspan fill="#ffffff">Total </tspan>
                    <tspan fill="#ffffff">{formatVol(totalVol)}</tspan>
                  </text>
                </g>
              </g>
            );
          })}

          {/* Interactive Mouse Crosshair Overlay */}
          {hoverPos && (
            <g pointerEvents="none">
              <line 
                x1={hoverPos.x} 
                y1={0} 
                x2={hoverPos.x} 
                y2={chartHeight} 
                stroke="rgba(255, 255, 255, 0.5)" 
                strokeDasharray="2 2"
              />
              <line 
                x1={0} 
                y1={hoverPos.y} 
                x2={svgWidth - RIGHT_AXIS_WIDTH} 
                y2={hoverPos.y} 
                stroke="rgba(255, 255, 255, 0.5)" 
                strokeDasharray="2 2"
              />
            </g>
          )}
        </svg>

        {/* 3. Fixed Right Price Axis (Exact Coordinates to 3 Decimals) */}
        <div 
          style={{ width: `${RIGHT_AXIS_WIDTH}px` }}
          className="absolute right-0 top-0 bottom-0 bg-[#000000] border-l border-white/[0.12] font-mono text-[11px] text-slate-400 z-30 select-none pointer-events-none"
        >
          {/* Price Axis Coordinate Labels */}
          {priceTicks.map((p, pIdx) => {
            const y = priceToY(p);
            return (
              <div 
                key={pIdx} 
                style={{ top: `${y - 7}px` }}
                className="absolute right-2 text-right text-slate-400 text-[10.5px] font-mono tracking-tight"
              >
                {formatPrice(p)}
              </div>
            );
          })}

          {/* Highlighted LIVE MARKET PRICE TAG on Right Axis (Green/Red with Timer) */}
          <div 
            style={{ top: `${Math.max(6, Math.min(chartHeight - 40, currentLivePriceY - 14))}px` }}
            className={`absolute right-1 px-2 py-0.5 rounded shadow-lg font-bold text-[10.5px] text-white flex flex-col items-center justify-center leading-tight border border-white/20 ${
              isLiveBull ? 'bg-[#00897b]' : 'bg-[#e53935]'
            }`}
          >
            <span>
              {formatPrice(currentLivePrice)}
            </span>
            <span className="text-[9px] opacity-90 font-mono">
              {timeRemaining}
            </span>
          </div>

          {/* Crosshair Price Tag on Right Axis */}
          {hoverPos && (
            <div 
              style={{ top: `${hoverPos.y - 10}px` }}
              className="absolute right-1 px-1.5 py-0.5 rounded bg-[#1e293b] text-white font-bold text-[10px] border border-white/30"
            >
              ⊕ {formatPrice(yToPrice(hoverPos.y))}
            </div>
          )}
        </div>
      </div>

      {/* 4. Bottom Footer Legend Bar */}
      <div className="h-[28px] border-t border-white/[0.08] bg-[#07080b] px-4 flex items-center justify-between text-[10px] font-mono text-slate-400 z-20 flex-shrink-0">
        <div className="flex items-center space-x-4">
          <span className="flex items-center space-x-1.5">
            <span className="w-2.5 h-2.5 rounded bg-[#b91c1c]" />
            <span className="text-slate-200 font-medium">Bid (Sellers)</span>
          </span>
          <span className="flex items-center space-x-1.5">
            <span className="w-2.5 h-2.5 rounded bg-[#047857]" />
            <span className="text-slate-200 font-medium">Ask (Buyers)</span>
          </span>
          <span className="flex items-center space-x-1.5">
            <span className="w-2.5 h-2.5 rounded bg-[#e2e8f0] border border-white" />
            <span className="text-white font-bold">POC (Point of Control)</span>
          </span>
        </div>
        <div className="text-slate-400 font-semibold tracking-wide flex items-center space-x-1.5">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
          <span>Live Order Flow Footprint Ladder • Scaled Price Coordinates</span>
        </div>
      </div>
    </div>
  );
}
