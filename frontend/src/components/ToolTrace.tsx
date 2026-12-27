import React, { useState } from 'react';
import { CheckCircle2, ChevronDown, ChevronRight, Loader2, Wrench, XCircle } from 'lucide-react';
import { ToolTraceStep } from '../types';

export const ToolTrace: React.FC<{ steps: ToolTraceStep[] }> = ({ steps }) => {
  const [open, setOpen] = useState(false);
  if (!steps.length) return null;

  const runningCount = steps.filter((s) => s.status === 'running').length;

  return (
    <div className="mb-2.5 rounded-xl border border-slate-200 bg-slate-50/80 text-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center justify-between px-3 py-2 text-left font-medium text-[#64748B] hover:text-[#17212B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B] rounded-xl"
      >
        <span className="flex items-center gap-2">
          <Wrench className="h-3.5 w-3.5 text-[#FC641B]" />
          <span>
            {runningCount > 0
              ? `${steps[steps.length - 1].label}…`
              : `MCP tools executed (${steps.length})`}
          </span>
        </span>
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
      </button>

      {open && (
        <ul className="space-y-1.5 border-t border-slate-200 px-3 py-2">
          {steps.map((step) => (
            <li key={step.id} className="flex items-center justify-between gap-2 text-[#17212B]">
              <div className="flex items-center gap-2 min-w-0">
                {step.status === 'running' && (
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[#FC641B]" />
                )}
                {step.status === 'completed' && (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[#16A34A]" />
                )}
                {step.status === 'failed' && (
                  <XCircle className="h-3.5 w-3.5 shrink-0 text-[#DC2626]" />
                )}
                <span className="truncate font-medium">{step.label}</span>
                <code className="rounded bg-white px-1.5 py-0.5 text-[10px] text-[#64748B] border border-slate-200">
                  {step.name}
                </code>
              </div>
              {step.durationMs !== undefined && (
                <span className="shrink-0 text-[11px] text-[#64748B]">{step.durationMs} ms</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};
