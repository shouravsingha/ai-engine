import React, { useState, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  X,
  BrainCircuit,
  RefreshCw,
  ShieldAlert,
  CheckCircle2,
  RotateCcw,
  Sparkles,
  TrendingUp,
  TrendingDown,
  Play
} from 'lucide-react';
import { sound } from '../utils/audio';

export default function HQLearnerDrawer({ isOpen, onClose }) {
  const [hqData, setHqData] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [actionMsg, setActionMsg] = useState('');

  const fetchHQ = async () => {
    try {
      setIsLoading(true);
      const res = await fetch('/api/hq/status');
      if (res.ok) {
        const data = await res.json();
        setHqData(data);
      }
    } catch (err) {
      console.error('HQ fetch error:', err);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      fetchHQ();
      setActionMsg('');
    }
  }, [isOpen]);

  const handleRunAudit = async () => {
    try {
      setIsLoading(true);
      const res = await fetch('/api/hq/run', { method: 'POST' });
      if (res.ok) {
        setActionMsg('Nightly HQ Audit completed & saved.');
        await fetchHQ();
      }
    } catch (err) {
      setActionMsg('Failed to run HQ audit.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleApplyProposal = async (id) => {
    try {
      setIsLoading(true);
      const res = await fetch(`/api/hq/apply?proposal_id=${id}`, { method: 'POST' });
      const data = await res.json();
      setActionMsg(data.status === 'applied'
        ? `Applied #${id}: ${data.param_path} -> ${data.applied_value}`
        : (data.message || 'Apply failed'));
      await fetchHQ();
    } catch (err) {
      setActionMsg('Failed to apply proposal.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleRollback = async () => {
    try {
      setIsLoading(true);
      const res = await fetch('/api/hq/rollback', { method: 'POST' });
      const data = await res.json();
      setActionMsg(data.status === 'rolled_back'
        ? `Rolled back #${data.proposal_id} (${data.param_path})`
        : (data.message || 'Rollback failed'));
      await fetchHQ();
    } catch (err) {
      setActionMsg('Failed to rollback.');
    } finally {
      setIsLoading(false);
    }
  };

  const buckets = hqData?.edge_matrix?.buckets || [];
  const quarantines = hqData?.active_quarantines || [];
  const pending = hqData?.pending_proposals || [];
  const applied = hqData?.applied_proposals || [];
  const postMortems = hqData?.recent_post_mortems || [];
  const report = hqData?.latest_report;

  return (
    <AnimatePresence>
      {isOpen && (
        <>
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
                <div className="p-2 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-400">
                  <BrainCircuit className="w-5 h-5" />
                </div>
                <div>
                  <div className="flex items-center space-x-2">
                    <span className="font-bold text-sm tracking-wide text-white">
                      HQ Auto-Learner
                    </span>
                    <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30">
                      {hqData?.hq_auto_apply ? 'Auto Mode (B)' : '1-Click Safe (A)'}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-400">
                    Edge Matrix • Soft Auto-Quarantine • Replay-Verified Proposals
                  </p>
                </div>
              </div>

              <div className="flex items-center space-x-2">
                <button
                  onClick={() => {
                    sound.playTick();
                    handleRunAudit();
                  }}
                  disabled={isLoading}
                  className="px-2.5 py-1 rounded-md text-xs font-mono font-medium flex items-center space-x-1 bg-amber-500/15 text-amber-300 border border-amber-500/30 hover:bg-amber-500/25 transition-colors"
                >
                  <Play className="w-3 h-3" />
                  <span>Run Audit</span>
                </button>
                <button
                  onClick={() => {
                    sound.playTick();
                    fetchHQ();
                  }}
                  disabled={isLoading}
                  className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.08] transition-colors"
                >
                  <RefreshCw className={`w-4 h-4 ${isLoading ? 'animate-spin text-amber-400' : ''}`} />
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

            {/* Content */}
            <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
              {actionMsg && (
                <div className="px-3 py-2 rounded-lg bg-blue-500/10 border border-blue-500/25 text-blue-300 font-mono">
                  {actionMsg}
                </div>
              )}

              {/* Latest Nightly Summary */}
              {report && (
                <div className="p-3.5 rounded-xl bg-white/[0.02] border border-white/[0.08] space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-slate-200 uppercase tracking-wider flex items-center space-x-1.5">
                      <Sparkles className="w-3.5 h-3.5 text-amber-400" />
                      <span>Nightly Report ({report.day_utc})</span>
                    </span>
                    <span className={`font-mono font-bold ${report.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      ${Number(report.net_pnl || 0).toFixed(2)} ({report.win_rate}% WR • PF {report.profit_factor})
                    </span>
                  </div>
                  {(report.recommendations || []).map((rec, i) => (
                    <div key={i} className="text-slate-300 text-[11px] bg-black/30 px-2.5 py-1.5 rounded border border-white/[0.04]">
                      • {rec}
                    </div>
                  ))}
                </div>
              )}

              {/* Pending Proposals (1-Click Apply) */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-300 uppercase tracking-wider">
                    Pending Config Proposals ({pending.length})
                  </span>
                  {applied.length > 0 && (
                    <button
                      onClick={() => {
                        sound.playTick();
                        handleRollback();
                      }}
                      className="px-2 py-1 rounded text-[11px] font-mono flex items-center space-x-1 bg-rose-500/10 text-rose-300 border border-rose-500/25 hover:bg-rose-500/20"
                    >
                      <RotateCcw className="w-3 h-3" />
                      <span>Rollback Last</span>
                    </button>
                  )}
                </div>

                {pending.length === 0 ? (
                  <div className="p-3 rounded-lg bg-white/[0.02] border border-white/[0.05] text-slate-500 italic">
                    No pending config proposals — current config matches empirical volatility.
                  </div>
                ) : (
                  pending.map((p) => (
                    <div key={p.id} className="p-3 rounded-xl bg-amber-500/[0.05] border border-amber-500/20 flex items-center justify-between gap-3">
                      <div className="space-y-1">
                        <div className="font-mono text-amber-300 font-semibold">
                          #{p.id} {p.param_path}: {String(p.current_value)} → {String(p.proposed_value)}
                        </div>
                        <div className="text-[11px] text-slate-300">{p.reason}</div>
                      </div>
                      <button
                        onClick={() => {
                          sound.playSuccess();
                          handleApplyProposal(p.id);
                        }}
                        className="px-3 py-1.5 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-500/35 hover:bg-emerald-500/30 font-mono font-semibold flex items-center space-x-1 shrink-0"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Apply</span>
                      </button>
                    </div>
                  ))
                )}
              </div>

              {/* Active Soft-Quarantines */}
              <div className="space-y-2">
                <span className="font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
                  <ShieldAlert className="w-3.5 h-3.5 text-rose-400" />
                  <span>Active Soft-Quarantined Buckets ({quarantines.length})</span>
                </span>
                {quarantines.length === 0 ? (
                  <div className="p-3 rounded-lg bg-white/[0.02] border border-white/[0.05] text-slate-500 italic">
                    No active bucket quarantines.
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    {quarantines.map((q) => (
                      <div key={q.bucket_key} className="p-2.5 rounded-lg bg-rose-500/[0.06] border border-rose-500/20 flex items-center justify-between">
                        <div>
                          <div className="font-mono text-rose-300 font-semibold">{q.bucket_key}</div>
                          <div className="text-[11px] text-slate-400">{q.reason}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Edge Matrix */}
              <div className="space-y-2">
                <span className="font-semibold text-slate-300 uppercase tracking-wider">
                  14-Day Edge Matrix (Pair × Setup × Session)
                </span>
                <div className="overflow-x-auto rounded-xl border border-white/[0.07]">
                  <table className="w-full text-left font-mono text-[11px]">
                    <thead className="bg-white/[0.03] text-slate-400">
                      <tr>
                        <th className="px-2.5 py-2">Bucket</th>
                        <th className="px-2 py-2 text-right">N</th>
                        <th className="px-2 py-2 text-right">WR%</th>
                        <th className="px-2 py-2 text-right">PF</th>
                        <th className="px-2 py-2 text-right">PnL</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.04]">
                      {buckets.slice(0, 12).map((b) => (
                        <tr key={b.bucket_key} className="hover:bg-white/[0.02]">
                          <td className="px-2.5 py-1.5 text-slate-200">
                            {b.symbol} • {b.setup_type} <span className="text-slate-500">({b.session})</span>
                          </td>
                          <td className="px-2.5 py-1.5 text-right text-slate-400">{b.samples}</td>
                          <td className="px-2.5 py-1.5 text-right text-slate-300">{b.win_rate}%</td>
                          <td className="px-2.5 py-1.5 text-right text-slate-300">{b.profit_factor}</td>
                          <td className={`px-2.5 py-1.5 text-right font-semibold ${b.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            ${Number(b.net_pnl).toFixed(2)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Recent Forensic Post-Mortems */}
              {postMortems.length > 0 && (
                <div className="space-y-2">
                  <span className="font-semibold text-slate-300 uppercase tracking-wider">
                    Recent Trade Post-Mortems
                  </span>
                  <div className="space-y-1.5">
                    {postMortems.slice(0, 6).map((pm) => (
                      <div key={pm.ticket} className="p-2.5 rounded-lg bg-white/[0.02] border border-white/[0.05] flex items-center justify-between gap-2">
                        <div className="space-y-0.5">
                          <div className="font-mono text-slate-200 flex items-center space-x-1.5">
                            {pm.pnl >= 0 ? <TrendingUp className="w-3.5 h-3.5 text-emerald-400" /> : <TrendingDown className="w-3.5 h-3.5 text-rose-400" />}
                            <span>#{pm.ticket} {pm.symbol} • {pm.verdict}</span>
                          </div>
                          <div className="text-[11px] text-slate-400">{pm.finding}</div>
                        </div>
                        <div className={`font-mono font-bold shrink-0 ${pm.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          ${Number(pm.pnl).toFixed(2)} ({pm.realized_r}R)
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
