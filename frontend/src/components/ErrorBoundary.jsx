import React from 'react';
import { AlertTriangle, RefreshCw } from 'lucide-react';

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null, errorInfo: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    this.setState({ errorInfo });
    console.error("ErrorBoundary caught an error:", error, errorInfo);
    try {
      fetch('/api/client_log', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          source: 'ErrorBoundary',
          name: error?.name,
          message: error?.message,
          stack: error?.stack,
          componentStack: errorInfo?.componentStack
        })
      });
    } catch (_) {}
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null, errorInfo: null });
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex-1 flex flex-col items-center justify-center p-6 bg-[#08090d] text-slate-200 font-mono text-xs select-none">
          <div className="max-w-md w-full p-4 rounded-xl bg-[#12141e] border border-rose-500/30 shadow-2xl space-y-3">
            <div className="flex items-center space-x-2 text-rose-400 font-bold">
              <AlertTriangle className="w-5 h-5 flex-shrink-0" />
              <span className="text-sm">Component Render Exception</span>
            </div>
            <p className="text-slate-400 text-[11px] font-sans leading-relaxed">
              An unexpected error occurred while rendering this view:
            </p>
            <div className="p-2 rounded bg-black/60 border border-white/10 text-rose-300 font-mono text-[10px] overflow-x-auto max-h-32">
              {this.state.error?.toString() || 'Unknown Error'}
            </div>
            <button
              onClick={this.handleReset}
              className="w-full py-2 px-3 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-300 border border-emerald-500/40 font-bold flex items-center justify-center space-x-2 transition-all"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Retry / Recover View</span>
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
