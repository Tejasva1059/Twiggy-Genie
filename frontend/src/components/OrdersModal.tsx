import React, { useEffect, useState } from 'react';
import { CheckCircle2, Clock, Package, RefreshCw, RotateCcw, Users, X, XCircle } from 'lucide-react';
import { api, ApiError, getStoredToken } from '../api/client';
import { Order, OrderStatus } from '../types';
import { formatDateTime, formatInr } from '../utils/format';

const STEPS: { key: OrderStatus; label: string }[] = [
  { key: 'PLACED', label: 'Placed' },
  { key: 'ACCEPTED', label: 'Accepted' },
  { key: 'PREPARING', label: 'Preparing' },
  { key: 'OUT_FOR_DELIVERY', label: 'Out for Delivery' },
  { key: 'DELIVERED', label: 'Delivered' },
];

type FilterTab = 'all' | 'active' | 'completed' | 'cancelled';

interface OrdersModalProps {
  open: boolean;
  onClose: () => void;
  onReorder: (order: Order) => Promise<void>;
  onError: (msg: string) => void;
}

export const OrdersModal: React.FC<OrdersModalProps> = ({ open, onClose, onReorder, onError }) => {
  const [orders, setOrders] = useState<Order[]>([]);
  const [selected, setSelected] = useState<Order | null>(null);
  const [filter, setFilter] = useState<FilterTab>('all');
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  const loadOrders = async () => {
    setLoading(true);
    try {
      const res = await api.listOrders(30, 0);
      setOrders(res.orders);
      if (selected) {
        const updated = res.orders.find((o) => o.order_id === selected.order_id);
        if (updated) setSelected(updated);
      }
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Could not load orders.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    loadOrders();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Authenticated SSE tracking + polling fallback for selected non-terminal order
  useEffect(() => {
    if (!open || !selected) return;
    if (selected.status === 'DELIVERED' || selected.status === 'CANCELLED') return;

    const controller = new AbortController();
    const token = getStoredToken();
    const base = import.meta.env.VITE_API_BASE_URL || '';

    (async () => {
      try {
        const res = await fetch(
          `${base}/api/orders/${encodeURIComponent(selected.order_id)}/events`,
          {
            headers: token ? { Authorization: `Bearer ${token}` } : {},
            signal: controller.signal,
          }
        );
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
            if (!ln.startsWith('data:')) continue;
            try {
              const ev = JSON.parse(ln.slice(5).trim()) as {
                order_id?: string;
                status?: OrderStatus;
                cancellable?: boolean;
              };
              if (ev.status) {
                setSelected((prev) =>
                  prev && prev.order_id === selected.order_id
                    ? { ...prev, status: ev.status!, cancellable: ev.cancellable ?? prev.cancellable }
                    : prev
                );
                setOrders((prev) =>
                  prev.map((o) =>
                    o.order_id === selected.order_id ? { ...o, status: ev.status! } : o
                  )
                );
              }
            } catch {
              // Ignore
            }
          }
        }
      } catch {
        // Fallback polling below
      }
    })();

    const timer = window.setInterval(async () => {
      try {
        const fresh = await api.trackOrder(selected.order_id);
        setSelected(fresh);
        setOrders((prev) => prev.map((o) => (o.order_id === fresh.order_id ? fresh : o)));
      } catch {
        // Ignore transient poll errors
      }
    }, 4000);

    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, selected?.order_id, selected?.status]);

  if (!open) return null;

  const filtered = orders.filter((o) => {
    if (filter === 'active') return o.status !== 'DELIVERED' && o.status !== 'CANCELLED';
    if (filter === 'completed') return o.status === 'DELIVERED';
    if (filter === 'cancelled') return o.status === 'CANCELLED';
    return true;
  });

  const handleCancel = async (order: Order) => {
    setBusyId(order.order_id);
    try {
      const updated = await api.cancelOrder(order.order_id);
      setSelected(updated);
      setOrders((prev) => prev.map((o) => (o.order_id === updated.order_id ? updated : o)));
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Could not cancel order.');
    } finally {
      setBusyId(null);
    }
  };

  const handleReorder = async (order: Order) => {
    setBusyId(order.order_id);
    try {
      await onReorder(order);
      onClose();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Could not reorder items.');
    } finally {
      setBusyId(null);
    }
  };

  const activeIdx = selected ? STEPS.findIndex((s) => s.key === selected.status) : -1;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Order history and tracking"
    >
      <div className="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex items-center gap-2">
            <Package className="h-5 w-5 text-[#FC641B]" />
            <h2 className="text-base font-bold text-[#17212B]">Orders & Live Tracking</h2>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={loadOrders}
              aria-label="Refresh orders"
              className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close orders dialog"
              className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex gap-1.5 border-b border-slate-100 bg-slate-50 px-5 py-2 text-xs">
          {(['all', 'active', 'completed', 'cancelled'] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => setFilter(tab)}
              className={`rounded-lg px-3 py-1 font-semibold capitalize ${
                filter === tab
                  ? 'bg-[#FC641B] text-white'
                  : 'text-[#64748B] hover:bg-slate-200/70'
              }`}
            >
              {tab}
            </button>
          ))}
        </div>

        <div className="grid flex-1 overflow-y-auto md:grid-cols-5">
          <div className="border-b border-slate-200 p-4 md:col-span-2 md:border-b-0 md:border-r">
            {filtered.length === 0 ? (
              <p className="py-10 text-center text-xs text-[#64748B]">
                {loading ? 'Loading orders…' : 'No matching orders.'}
              </p>
            ) : (
              <ul className="space-y-2">
                {filtered.map((o) => {
                  const isSel = selected?.order_id === o.order_id;
                  const ts = o.created_at ?? o.created ?? 0;
                  return (
                    <li key={o.order_id}>
                      <button
                        type="button"
                        onClick={() => setSelected(o)}
                        className={`w-full rounded-xl border p-3 text-left text-xs transition-colors ${
                          isSel
                            ? 'border-[#FC641B] bg-orange-50/70'
                            : 'border-slate-200 hover:bg-slate-50'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-[#17212B]">#{o.order_id}</span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                              o.status === 'CANCELLED'
                                ? 'bg-red-50 text-[#DC2626]'
                                : o.status === 'DELIVERED'
                                ? 'bg-green-50 text-[#16A34A]'
                                : 'bg-orange-100 text-[#FC641B]'
                            }`}
                          >
                            {o.status}
                          </span>
                        </div>
                        <div className="mt-1 flex items-center gap-1.5 truncate font-medium text-[#17212B]">
                          {o.is_group_order && (
                            <span className="inline-flex items-center gap-0.5 rounded bg-orange-100 px-1.5 py-0.5 text-[9px] font-bold text-[#FC641B]">
                              <Users className="h-2.5 w-2.5" /> Group
                            </span>
                          )}
                          <span className="truncate">
                            {o.restaurant_name || o.cart.restaurant_name || 'Restaurant'}
                          </span>
                        </div>
                        <div className="mt-1 flex items-center justify-between text-[#64748B]">
                          <span>{ts ? formatDateTime(ts) : ''}</span>
                          <span className="font-semibold text-[#17212B]">
                            {formatInr(o.total_amount ?? o.cart.total)}
                          </span>
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="p-5 md:col-span-3">
            {!selected ? (
              <div className="flex h-full items-center justify-center py-12 text-xs text-[#64748B]">
                Select an order to inspect live tracking, items, or reorder.
              </div>
            ) : (
              <div className="space-y-4">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-bold text-[#17212B]">
                      Order #{selected.order_id} {selected.is_group_order ? '(Group Order)' : ''}
                    </h3>
                    <p className="text-xs text-[#64748B]">
                      {selected.restaurant_name || selected.cart.restaurant_name} ·{' '}
                      {(selected.created_at ?? selected.created)
                        ? formatDateTime((selected.created_at ?? selected.created)!)
                        : ''}
                    </p>
                  </div>
                  <span className="text-sm font-bold text-[#17212B]">
                    {formatInr(selected.total_amount ?? selected.cart.total)}
                  </span>
                </div>

                {selected.status === 'CANCELLED' ? (
                  <div className="flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs font-semibold text-[#DC2626]">
                    <XCircle className="h-4 w-4" />
                    <span>This order was cancelled.</span>
                  </div>
                ) : (
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                    <div className="mb-2.5 flex items-center justify-between text-xs">
                      <span className="font-semibold text-[#17212B]">Live Tracking Timeline</span>
                      <span className="inline-flex items-center gap-1 text-[#64748B]">
                        <Clock className="h-3.5 w-3.5" />
                        ETA {selected.estimated_delivery_time ?? selected.eta_minutes ?? 30} min
                      </span>
                    </div>
                    <ol className="space-y-2">
                      {STEPS.map((step, i) => {
                        const done = i <= activeIdx;
                        return (
                          <li key={step.key} className="flex items-center gap-2.5 text-xs">
                            <CheckCircle2
                              className={`h-4 w-4 shrink-0 ${
                                done ? 'text-[#16A34A]' : 'text-slate-300'
                              }`}
                            />
                            <span
                              className={
                                done ? 'font-semibold text-[#17212B]' : 'text-[#64748B]'
                              }
                            >
                              {step.label}
                            </span>
                          </li>
                        );
                      })}
                    </ol>
                  </div>
                )}

                <div>
                  <h4 className="mb-2 text-xs font-bold uppercase tracking-wide text-[#64748B]">
                    Items
                  </h4>
                  <ul className="space-y-1.5 text-xs">
                    {selected.cart.items.map((item) => {
                      const q = selected.cart.quantities[item.dish_id] ?? 1;
                      return (
                        <li key={item.dish_id} className="flex justify-between">
                          <span>
                            {q} × {item.name}
                          </span>
                          <span className="font-semibold">{formatInr(item.price * q)}</span>
                        </li>
                      );
                    })}
                  </ul>
                </div>

                <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-200">
                  <button
                    type="button"
                    disabled={busyId === selected.order_id}
                    onClick={() => handleReorder(selected)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[#FC641B] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#E55510] disabled:opacity-50"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    <span>Reorder</span>
                  </button>

                  {selected.cancellable && (
                    <button
                      type="button"
                      disabled={busyId === selected.order_id}
                      onClick={() => handleCancel(selected)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-red-200 bg-white px-3.5 py-2 text-xs font-semibold text-[#DC2626] hover:bg-red-50 disabled:opacity-50"
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      <span>Cancel Order</span>
                    </button>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
