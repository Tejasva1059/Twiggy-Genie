import React, { useEffect, useRef, useState } from 'react';
import {
  Check,
  Copy,
  Crown,
  Lock,
  LogOut,
  Minus,
  Plus,
  Share2,
  ShieldAlert,
  Trash2,
  Unlock,
  Users,
  X,
} from 'lucide-react';
import { api, ApiError, getStoredToken } from '../api/client';
import { GroupCheckoutPreview, GroupOrderView } from '../types';
import { formatInr } from '../utils/format';

interface GroupOrderModalProps {
  open: boolean;
  groups: GroupOrderView[];
  activeGroupId: string | null;
  onSelectGroup: (id: string) => void;
  onGroupsChanged: (groups: GroupOrderView[]) => void;
  onClose: () => void;
  onToast: (msg: string, type?: 'error' | 'info') => void;
}

export const GroupOrderModal: React.FC<GroupOrderModalProps> = ({
  open,
  groups,
  activeGroupId,
  onSelectGroup,
  onGroupsChanged,
  onClose,
  onToast,
}) => {
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('Team Lunch');
  const [budget, setBudget] = useState('1500');
  const [maxParticipants, setMaxParticipants] = useState('10');
  const [inviteUrl, setInviteUrl] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [preview, setPreview] = useState<GroupCheckoutPreview | null>(null);
  const [stage2ConfId, setStage2ConfId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const active = groups.find((g) => g.group_id === activeGroupId) || groups[0] || null;
  const prevGroupIdRef = useRef<string | null>(null);

  const refreshGroups = async () => {
    try {
      const list = await api.listGroups();
      onGroupsChanged(list);
    } catch {
      // Ignore transient refresh error
    }
  };

  // Clear invite link and stale preview only when switching from one group to a different group
  useEffect(() => {
    const cur = active?.group_id ?? null;
    if (prevGroupIdRef.current && cur && prevGroupIdRef.current !== cur) {
      setInviteUrl(null);
      setPreview(null);
      setStage2ConfId(null);
    }
    prevGroupIdRef.current = cur;
  }, [active?.group_id]);

  // Invalidate checkout preview whenever cart version, budget, status, or membership changes
  useEffect(() => {
    if (!preview || !active) return;
    if (
      active.group_id !== preview.group_id ||
      active.cart_version !== preview.cart_version ||
      active.members.length !== preview.participants.length ||
      (active.status !== 'OPEN' && active.status !== 'LOCKED')
    ) {
      setPreview(null);
      setStage2ConfId(null);
    }
  }, [
    active,
    preview,
    active?.group_id,
    active?.cart_version,
    active?.group_budget,
    active?.status,
    active?.members.length,
  ]);

  // Invalidate preview on expiration
  useEffect(() => {
    if (!preview?.expires_at) return;
    const msLeft = preview.expires_at * 1000 - Date.now();
    if (msLeft <= 0) {
      setPreview(null);
      setStage2ConfId(null);
      return;
    }
    const t = window.setTimeout(() => {
      setPreview(null);
      setStage2ConfId(null);
      onToast('Group checkout preview expired. Please request a new preview.');
    }, msLeft);
    return () => window.clearTimeout(t);
  }, [preview?.expires_at, onToast]);

  // Authenticated SSE stream + reconnection + polling fallback for real-time group sync
  useEffect(() => {
    if (!open || !active) return;
    const controller = new AbortController();
    const token = getStoredToken();
    const base = import.meta.env.VITE_API_BASE_URL || '';
    let reconnectTimer: number | null = null;

    const connect = async () => {
      try {
        const res = await fetch(`${base}/api/groups/${encodeURIComponent(active.group_id)}/events`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          signal: controller.signal,
        });
        if (!res.ok || !res.body) return;
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buf = '';
        let doneReading = false;
        while (!doneReading) {
          const { value, done } = await reader.read();
          if (done) {
            doneReading = true;
            break;
          }
          buf += decoder.decode(value, { stream: true });
          const lines = buf.split('\n');
          buf = lines.pop() ?? '';
          for (const ln of lines) {
            if (ln.startsWith('data:')) {
              try {
                const ev = JSON.parse(ln.slice(5).trim()) as { event?: string };
                if (ev.event === 'access_revoked') {
                  refreshGroups();
                  return;
                }
              } catch {
                // Ignore non-JSON lines
              }
              refreshGroups();
            }
          }
        }
      } catch {
        // Fallback polling & reconnect below
      }
      if (!controller.signal.aborted) {
        reconnectTimer = window.setTimeout(connect, 3000);
      }
    };
    connect();

    const poll = window.setInterval(refreshGroups, 5000);
    return () => {
      controller.abort();
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      window.clearInterval(poll);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, active?.group_id]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const res = await api.createGroup({
        name: name.trim() || 'Group Order',
        group_budget: Math.max(1, Math.round(Number(budget) || 1500)),
        max_participants: Math.max(2, Math.min(50, Math.round(Number(maxParticipants) || 10))),
      });
      setInviteUrl(`${window.location.origin}${res.invite_url}`);
      setCreating(false);
      await refreshGroups();
      onSelectGroup(res.group.group_id);
      onToast(`Created group "${res.group.name}"`, 'info');
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : 'Failed to create group.');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateInvite = async () => {
    if (!active) return;
    setBusy(true);
    try {
      const res = await api.createGroupInvite(active.group_id, 10);
      setInviteUrl(`${window.location.origin}${res.invite_url}`);
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : 'Failed to generate invite.');
    } finally {
      setBusy(false);
    }
  };

  const handlePreview = async () => {
    if (!active) return;
    setBusy(true);
    try {
      const p = await api.previewGroupOrder(active.group_id);
      setPreview(p);
      setStage2ConfId(null);
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : 'Cannot preview group order.');
    } finally {
      setBusy(false);
    }
  };

  const handlePlaceOrder = async () => {
    if (!active || !preview) return;
    const cid = stage2ConfId || preview.confirmation_id;
    setBusy(true);
    try {
      const res = await api.placeGroupOrder(active.group_id, cid);
      if (res.requires_second_confirmation && res.confirmation_id) {
        setStage2ConfId(res.confirmation_id);
        onToast(res.message, 'info');
      } else {
        setPreview(null);
        setStage2ConfId(null);
        await refreshGroups();
        onToast(res.message, 'info');
      }
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : 'Group order placement failed.');
    } finally {
      setBusy(false);
    }
  };

  const pct = active ? Math.min(100, Math.round((active.total / Math.max(1, active.group_budget)) * 100)) : 0;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Group Order Management"
    >
      <div className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex items-center gap-2">
            <Users className="h-5 w-5 text-[#FC641B]" />
            <h2 className="text-base font-bold text-[#17212B]">Group Orders & Shared Cart</h2>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setCreating((c) => !c);
                setPreview(null);
              }}
              className="rounded-xl bg-[#FC641B] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#E55510]"
            >
              {creating ? 'Back' : '+ Create Group Order'}
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close group orders"
              className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-5">
          {creating || !active ? (
            <form onSubmit={handleCreate} className="mx-auto max-w-md space-y-4 text-xs">
              <h3 className="text-sm font-bold text-[#17212B]">Create a New Group Order</h3>
              <div>
                <label className="mb-1 block font-semibold">Group Name</label>
                <input
                  type="text"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block font-semibold">Group Budget (₹)</label>
                  <input
                    type="number"
                    min={50}
                    required
                    value={budget}
                    onChange={(e) => setBudget(e.target.value)}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-semibold">Max Participants</label>
                  <input
                    type="number"
                    min={2}
                    max={50}
                    required
                    value={maxParticipants}
                    onChange={(e) => setMaxParticipants(e.target.value)}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  />
                </div>
              </div>
              <button
                type="submit"
                disabled={busy}
                className="w-full rounded-xl bg-[#FC641B] py-2.5 text-sm font-semibold text-white hover:bg-[#E55510] disabled:opacity-50"
              >
                {busy ? 'Creating…' : 'Create Group Order'}
              </button>
            </form>
          ) : (
            <div className="space-y-5 text-xs">
              {groups.length > 1 && (
                <div className="flex flex-wrap gap-2">
                  {groups.map((g) => (
                    <button
                      key={g.group_id}
                      type="button"
                      onClick={() => {
                        onSelectGroup(g.group_id);
                        setPreview(null);
                      }}
                      className={`rounded-xl border px-3 py-1.5 font-semibold ${
                        g.group_id === active.group_id
                          ? 'border-[#FC641B] bg-orange-50 text-[#FC641B]'
                          : 'border-slate-200 text-[#64748B]'
                      }`}
                    >
                      {g.name} ({g.status})
                    </button>
                  ))}
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-slate-50/70 p-4">
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="text-base font-bold text-[#17212B]">{active.name}</h3>
                    <span className="rounded-full bg-orange-100 px-2.5 py-0.5 text-[11px] font-bold text-[#FC641B]">
                      {active.status}
                    </span>
                    {active.is_owner && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800">
                        <Crown className="h-3 w-3" /> Owner
                      </span>
                    )}
                  </div>
                  <p className="mt-0.5 text-[#64748B]">
                    {active.restaurant_name ? `${active.restaurant_name} · ` : 'Any restaurant · '}
                    {active.city} · Cart v{active.cart_version}
                  </p>
                </div>

                <div className="flex flex-wrap gap-2">
                  {active.is_owner && active.status !== 'ORDERED' && active.status !== 'CANCELLED' && (
                    <>
                      <button
                        type="button"
                        onClick={handleGenerateInvite}
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 font-semibold hover:bg-slate-50"
                      >
                        <Share2 className="h-3.5 w-3.5 text-[#FC641B]" />
                        <span>Invite Link</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => api.lockGroup(active.group_id, active.status !== 'LOCKED').then(refreshGroups)}
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 font-semibold hover:bg-slate-50"
                      >
                        {active.status === 'LOCKED' ? (
                          <>
                            <Unlock className="h-3.5 w-3.5 text-[#16A34A]" />
                            <span>Unlock Cart</span>
                          </>
                        ) : (
                          <>
                            <Lock className="h-3.5 w-3.5 text-amber-600" />
                            <span>Lock Cart</span>
                          </>
                        )}
                      </button>
                      <button
                        type="button"
                        onClick={() => api.cancelGroup(active.group_id).then(refreshGroups)}
                        className="rounded-xl border border-red-200 bg-white px-3 py-1.5 font-semibold text-[#DC2626] hover:bg-red-50"
                      >
                        Cancel Group
                      </button>
                    </>
                  )}
                  {!active.is_owner && active.status === 'OPEN' && (
                    <button
                      type="button"
                      onClick={() => api.leaveGroup(active.group_id).then(refreshGroups)}
                      className="inline-flex items-center gap-1 rounded-xl border border-red-200 bg-white px-3 py-1.5 font-semibold text-[#DC2626] hover:bg-red-50"
                    >
                      <LogOut className="h-3.5 w-3.5" />
                      <span>Leave Group</span>
                    </button>
                  )}
                </div>
              </div>

              {inviteUrl && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-orange-200 bg-orange-50/70 p-3">
                  <code className="truncate text-[11px] text-[#17212B]">{inviteUrl}</code>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard?.writeText(inviteUrl);
                        setCopied(true);
                        window.setTimeout(() => setCopied(false), 1500);
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-white px-2.5 py-1 font-semibold border border-slate-200"
                    >
                      {copied ? <Check className="h-3.5 w-3.5 text-[#16A34A]" /> : <Copy className="h-3.5 w-3.5" />}
                      <span>{copied ? 'Copied' : 'Copy invitation link'}</span>
                    </button>
                    <a
                      href={`https://wa.me/?text=${encodeURIComponent(`Join my Twiggy Genie group order: ${inviteUrl}`)}`}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded-lg bg-[#16A34A] px-2.5 py-1 font-semibold text-white"
                    >
                      Share via WhatsApp
                    </a>
                  </div>
                </div>
              )}

              {active.is_owner && active.invitations.some((i) => !i.revoked) && (
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="font-semibold text-[#64748B]">Active Invitations:</span>
                  {active.invitations
                    .filter((i) => !i.revoked)
                    .map((inv) => (
                      <span
                        key={inv.invite_id}
                        className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5"
                      >
                        <span>{inv.invite_id}</span>
                        <button
                          type="button"
                          onClick={() =>
                            api
                              .revokeGroupInvite(active.group_id, inv.invite_id)
                              .then(refreshGroups)
                              .catch((e) => onToast(e.message))
                          }
                          className="font-semibold text-[#DC2626] hover:underline"
                        >
                          Revoke
                        </button>
                      </span>
                    ))}
                </div>
              )}

              {/* Budget progress */}
              <div>
                <div className="mb-1 flex justify-between font-semibold">
                  <span>
                    Group Total: {formatInr(active.total)} / {formatInr(active.group_budget)}
                  </span>
                  <span className="text-[#16A34A]">Remaining: {formatInr(active.remaining_budget)}</span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full bg-[#FC641B]" style={{ width: `${pct}%` }} />
                </div>
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                {/* Participants */}
                <div className="rounded-2xl border border-slate-200 p-4">
                  <h4 className="mb-2.5 font-bold text-[#17212B]">
                    Participants ({active.members.length})
                  </h4>
                  <ul className="space-y-2">
                    {active.members.map((m) => (
                      <li key={m.uid} className="flex items-center justify-between rounded-xl bg-slate-50 px-3 py-2">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-[#17212B]">{m.display_name}</span>
                          {m.role === 'owner' && (
                            <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-800">
                              Owner
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2">
                          <span className="font-bold">{formatInr(m.subtotal)}</span>
                          {active.is_owner && m.role !== 'owner' && active.status === 'OPEN' && (
                            <button
                              type="button"
                              onClick={() => api.removeGroupMember(active.group_id, m.uid).then(refreshGroups)}
                              aria-label={`Remove ${m.display_name}`}
                              className="text-[#DC2626] hover:underline"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>

                {/* Member-wise Cart */}
                <div className="rounded-2xl border border-slate-200 p-4">
                  <h4 className="mb-2.5 font-bold text-[#17212B]">Shared Cart Items</h4>
                  {active.items.length === 0 ? (
                    <p className="py-6 text-center text-[#64748B]">
                      No items yet. Click &ldquo;+ Group&rdquo; on any recommendation card to add dishes.
                    </p>
                  ) : (
                    <ul className="space-y-2">
                      {active.items.map((it) => (
                        <li key={it.id} className="rounded-xl border border-slate-100 p-2.5">
                          <div className="flex justify-between font-semibold text-[#17212B]">
                            <span>
                              {it.name} {it.is_shared ? '(Shared)' : `(${it.intended_name})`}
                            </span>
                            <span>{formatInr(it.line_total)}</span>
                          </div>
                          {active.status === 'OPEN' &&
                            (active.is_owner || it.intended_uid === active.viewer_uid) && (
                            <div className="mt-1.5 flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() =>
                                  api
                                    .mutateGroupCart(active.group_id, {
                                      dish_id: it.dish_id,
                                      quantity: it.quantity - 1,
                                      mode: 'set',
                                      item_id: it.id,
                                      intended_uid: it.intended_uid,
                                      is_shared: it.is_shared,
                                      shared_with: it.shared_with,
                                      expected_version: active.cart_version,
                                    })
                                    .then(refreshGroups)
                                    .catch((e) => {
                                      if (e instanceof ApiError && e.status === 409) refreshGroups();
                                      onToast(e.message);
                                    })
                                }
                                aria-label={`Decrease ${it.name}`}
                                className="rounded border p-1"
                              >
                                <Minus className="h-3 w-3" />
                              </button>
                              <span className="font-bold">{it.quantity}</span>
                              <button
                                type="button"
                                onClick={() =>
                                  api
                                    .mutateGroupCart(active.group_id, {
                                      dish_id: it.dish_id,
                                      quantity: it.quantity + 1,
                                      mode: 'set',
                                      item_id: it.id,
                                      intended_uid: it.intended_uid,
                                      is_shared: it.is_shared,
                                      shared_with: it.shared_with,
                                      expected_version: active.cart_version,
                                    })
                                    .then(refreshGroups)
                                    .catch((e) => {
                                      if (e instanceof ApiError && e.status === 409) refreshGroups();
                                      onToast(e.message);
                                    })
                                }
                                aria-label={`Increase ${it.name}`}
                                className="rounded border p-1"
                              >
                                <Plus className="h-3 w-3" />
                              </button>
                            </div>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>

              {/* Owner Checkout Preview */}
              {active.is_owner && active.items.length > 0 && active.status !== 'ORDERED' && active.status !== 'CANCELLED' && (
                <div className="rounded-2xl border border-orange-200 bg-orange-50/50 p-4">
                  {!preview ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={handlePreview}
                      className="rounded-xl bg-[#FC641B] px-4 py-2 text-xs font-semibold text-white hover:bg-[#E55510]"
                    >
                      Preview Group Order
                    </button>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex items-center gap-2 font-bold text-[#17212B]">
                        {(preview.requires_second_confirmation || stage2ConfId) && (
                          <ShieldAlert className="h-4 w-4 text-amber-600" />
                        )}
                        <span>
                          {stage2ConfId
                            ? 'High-Value Group Order — Second Confirmation Required'
                            : `Group Checkout Preview — ${preview.restaurant_name}`}
                        </span>
                      </div>
                      <p className="text-[#64748B]">
                        Total: <strong className="text-[#17212B]">{formatInr(preview.total)}</strong> · ETA{' '}
                        {preview.eta_minutes} min · Deliver to: {preview.delivery_address}
                      </p>
                      <ul className="space-y-1 text-[11px] text-[#64748B]">
                        {preview.participants.map((p) => (
                          <li key={p.uid}>
                            {p.display_name}: <strong className="text-[#17212B]">{formatInr(p.subtotal)}</strong>
                          </li>
                        ))}
                      </ul>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={handlePlaceOrder}
                          className="rounded-xl bg-[#16A34A] px-4 py-2 font-semibold text-white hover:bg-green-700"
                        >
                          {stage2ConfId ? 'Confirm Final Placement' : 'Confirm Group Order'}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setPreview(null);
                            setStage2ConfId(null);
                          }}
                          className="rounded-xl border border-slate-300 bg-white px-4 py-2 font-semibold"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
