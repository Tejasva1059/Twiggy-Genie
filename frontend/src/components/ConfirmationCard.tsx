import React from 'react';
import { AlertTriangle, Check, ShieldAlert, X } from 'lucide-react';
import { ConfirmationPrompt } from '../types';
import { formatInr } from '../utils/format';

interface ConfirmationCardProps {
  prompt: ConfirmationPrompt;
  busy?: boolean;
  onConfirm: (prompt: ConfirmationPrompt) => void;
  onDecline: (prompt: ConfirmationPrompt) => void;
}

export const ConfirmationCard: React.FC<ConfirmationCardProps> = ({
  prompt,
  busy,
  onConfirm,
  onDecline,
}) => {
  const isInvalidated = Boolean(prompt.invalidatedReason) || prompt.expired;
  const disabled = busy || !prompt.acknowledged || prompt.consumed || isInvalidated;

  const title =
    prompt.requires_second_confirmation ||
    prompt.action === 'high_value_stage1' ||
    prompt.action === 'high_value_stage2'
      ? 'High-Value Order Confirmation'
      : prompt.action === 'budget_approval'
      ? 'Temporary Budget Approval Required'
      : prompt.action === 'cancel_order'
      ? 'Order Cancellation Confirmation'
      : 'Order Confirmation';

  const isWarning =
    Boolean(prompt.requires_second_confirmation) ||
    prompt.action === 'high_value_stage1' ||
    prompt.action === 'high_value_stage2' ||
    prompt.action === 'budget_approval' ||
    prompt.action === 'cancel_order';

  return (
    <div
      className={`mt-3 rounded-2xl border p-4 ${
        isInvalidated
          ? 'border-slate-200 bg-slate-50 opacity-80'
          : isWarning
          ? 'border-amber-300 bg-amber-50/70'
          : 'border-orange-200 bg-orange-50/60'
      }`}
      data-testid="confirmation-card"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2">
          {isWarning ? (
            <ShieldAlert className="h-5 w-5 shrink-0 text-amber-600" />
          ) : (
            <AlertTriangle className="h-5 w-5 shrink-0 text-[#FC641B]" />
          )}
          <div>
            <h4 className="text-sm font-semibold text-[#17212B]">{title}</h4>
            {prompt.total !== undefined && prompt.total > 0 && (
              <p className="text-xs font-medium text-[#64748B]">
                Authoritative Total: <strong className="text-[#17212B]">{formatInr(prompt.total)}</strong>
              </p>
            )}
          </div>
        </div>

        {prompt.consumed && (
          <span className="rounded-full bg-green-100 px-2.5 py-0.5 text-[11px] font-semibold text-[#16A34A]">
            Completed
          </span>
        )}
        {isInvalidated && !prompt.consumed && (
          <span className="rounded-full bg-slate-200 px-2.5 py-0.5 text-[11px] font-semibold text-[#64748B]">
            {prompt.invalidatedReason?.toLowerCase().includes('declined')
              ? 'Declined'
              : prompt.invalidatedReason?.toLowerCase().includes('superseded')
              ? 'Superseded'
              : prompt.invalidatedReason?.toLowerCase().includes('cart changed')
              ? 'Cart changed'
              : 'Expired'}
          </span>
        )}
      </div>

      {isInvalidated && !prompt.consumed && (
        <p className="mt-2 text-xs font-medium text-[#DC2626]" role="status">
          {prompt.invalidatedReason || 'Confirmation expired. Please request a new preview.'}
        </p>
      )}

      {!prompt.acknowledged && !prompt.consumed && !isInvalidated && (
        <p className="mt-2 text-xs text-[#64748B]">Verifying delivery with backend…</p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={disabled}
          onClick={() => onConfirm(prompt)}
          className="inline-flex items-center gap-1.5 rounded-xl bg-[#16A34A] px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-green-700 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#16A34A]"
        >
          <Check className="h-3.5 w-3.5" />
          <span>{prompt.action === 'budget_approval' ? 'Approve Budget' : 'Confirm'}</span>
        </button>

        <button
          type="button"
          disabled={disabled}
          onClick={() => onDecline(prompt)}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-[#17212B] transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B]"
        >
          <X className="h-3.5 w-3.5" />
          <span>Decline</span>
        </button>
      </div>
    </div>
  );
};
