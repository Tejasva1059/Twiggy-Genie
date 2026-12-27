import React, { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Clock, Package, Radio, RefreshCw, Users, XCircle } from 'lucide-react';
import { api, ApiError, getStoredToken } from '../api/client';
import { Order, OrderStatus } from '../types';
import { formatInr, formatTime } from '../utils/format';

const STEPS: { key: OrderStatus; label: string }[] = [
  { key: 'PLACED', label: 'Placed' },
  { key: 'ACCEPTED', label: 'Accepted' },
  { key: 'PREPARING', label: 'Preparing' },
  { key: 'OUT_FOR_DELIVERY', label: 'Out for Delivery' },
  { key: 'DELIVERED', label: 'Delivered' },
];

const READABLE_MSG: Record<OrderStatus, string> = {
  PLACED: 'Your order has been placed.',
  ACCEPTED: 'Your order has been accepted.',
  PREPARING: 'The restaurant is preparing your food.',
  OUT_FOR_DELIVERY: 'Your order is out for delivery.',
  DELIVERED: 'Your order has been delivered.',
  CANCELLED: 'Your order has been cancelled.',
};

interface OrderTrackingCardProps {
  orderId: string;
  onStatusAnnouncement?: (msg: string) => void;
  onError?: (msg: string) => void;
}

export const OrderTrackingCard: React.FC<OrderTrackingCardProps> = ({
  orderId,
  onStatusAnnouncement,
  onError,
}) => {
  const [order, setOrder] = useState<Order | null>(null);
  const [connMode, setConnMode] = useState<'live' | 'reconnecting' | 'polling' | 'terminal'>('live');
  const [lastUpdated, setLastUpdated] = useState<number>(Date.now() / 1000);
  const [cancelling, setCancelling] = useState(false);
  const lastStatusRef = useRef<OrderStatus | null>(null);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const token = getStoredToken();
    const base = import.meta.env.VITE_API_BASE_URL || '';
    let reconnectTimer: number | null = null;
    let pollTimer: number | null = null;

    const applyStatus = (nextStatus: OrderStatus, eta?: number, cancellable?: boolean) => {
      if (!active) return;
      if (lastStatusRef.current && lastStatusRef.current !== nextStatus) {
        onStatusAnnouncement?.(READABLE_MSG[nextStatus] || nextStatus);
      }
      lastStatusRef.current = nextStatus;
      setLastUpdated(Date.now() / 1000);
      setOrder((prev) =>
        prev
          ? {
              ...prev,
              status: nextStatus,
              estimated_delivery_time: eta ?? prev.estimated_delivery_time,
              cancellable: cancellable ?? prev.cancellable,
            }
          : prev
      );
      if (nextStatus === 'DELIVERED' || nextStatus === 'CANCELLED') {
        setConnMode('terminal');
        if (pollTimer !== null) window.clearInterval(pollTimer);
      }
    };

    // Initial full snapshot for items, restaurant, total
    api
      .trackOrder(orderId)
      .then((o) => {
        if (!active) return;
        setOrder(o);
        lastStatusRef.current = o.status;
        if (o.status === 'DELIVERED' || o.status === 'CANCELLED') {
          setConnMode('terminal');
        }
      })
      .catch(() => {});

    const startPollingFallback = () => {
      if (pollTimer !== null) return;
      setConnMode('polling');
      pollTimer = window.setInterval(async () => {
        try {
          const fresh = await api.trackOrder(orderId);
          if (!active) return;
          setOrder(fresh);
          applyStatus(fresh.status, fresh.estimated_delivery_time, fresh.cancellable);
        } catch {
          // Ignore transient poll errors
        }
      }, 4000);
    };

    const connectSse = async () => {
      try {
        const res = await fetch(`${base}/api/orders/${encodeURIComponent(orderId)}/events`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          signal: controller.signal,
        });
        if (!res.ok || !res.body) {
          startPollingFallback();
          return;
        }
        setConnMode('live');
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
                status?: OrderStatus;
                eta_minutes?: number;
                cancellable?: boolean;
              };
              if (ev.status) {
                applyStatus(ev.status, ev.eta_minutes, ev.cancellable);
                if (ev.status === 'DELIVERED' || ev.status === 'CANCELLED') return;
              }
            } catch {
              // Ignore keepalive/malformed
            }
          }
        }
      } catch {
        if (!active || controller.signal.aborted) return;
        setConnMode('reconnecting');
        startPollingFallback();
        reconnectTimer = window.setTimeout(connectSse, 4000);
      }
    };

    connectSse();

    return () => {
      active = false;
      controller.abort();
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (pollTimer !== null) window.clearInterval(pollTimer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId]);

  if (!order) {
    return (
      <div className="mt-3 rounded-2xl border border-slate-200 bg-slate-50 p-3.5 text-xs text-[#64748B]">
        Loading live tracking for #{orderId}…
      </div>
    );
  }

  const activeIdx = STEPS.findIndex((s) => s.key === order.status);
  const eta = order.estimated_delivery_time ?? order.eta_minutes ?? 30;
  const total = order.total_amount ?? order.cart.total;

  return (
    <div
      className="mt-3 rounded-2xl border border-orange-200 bg-orange-50/40 p-4 text-xs"
      data-testid="order-tracking-card"
      role="region"
      aria-label={`Live tracking for order ${order.order_id}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Package className="h-4 w-4 text-[#FC641B]" />
          <span className="font-bold text-[#17212B]">Order #{order.order_id}</span>
          {order.is_group_order && (
            <span className="inline-flex items-center gap-1 rounded-full bg-orange-100 px-2 py-0.5 text-[10px] font-bold text-[#FC641B]">
              <Users className="h-3 w-3" /> Group
            </span>
          )}
        </div>
        <span
          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
            connMode === 'live'
              ? 'bg-green-100 text-[#16A34A]'
              : connMode === 'reconnecting'
              ? 'bg-amber-100 text-amber-800'
              : connMode === 'polling'
              ? 'bg-slate-200 text-[#17212B]'
              : 'bg-slate-100 text-[#64748B]'
          }`}
        >
          {connMode === 'live' && <Radio className="h-3 w-3 animate-pulse" />}
          {connMode === 'reconnecting' && <RefreshCw className="h-3 w-3 animate-spin" />}
          <span>
            {connMode === 'live'
              ? 'Live SSE'
              : connMode === 'reconnecting'
              ? 'Reconnecting…'
              : connMode === 'polling'
              ? 'Polling fallback'
              : order.status}
          </span>
        </span>
      </div>

      <p className="mt-1.5 font-semibold text-[#17212B]" role="status">
        {READABLE_MSG[order.status] || order.status}
      </p>
      <p className="mt-0.5 text-[#64748B]">
        {order.restaurant_name || order.cart.restaurant_name} · Total {formatInr(total)} ·{' '}
        <Clock className="inline h-3 w-3" /> ETA {eta} min · Updated {formatTime(lastUpdated)}
      </p>

      {order.status === 'CANCELLED' ? (
        <div className="mt-2.5 flex items-center gap-1.5 font-semibold text-[#DC2626]">
          <XCircle className="h-4 w-4" />
          <span>Cancelled</span>
        </div>
      ) : (
        <ol className="mt-3 flex flex-wrap items-center gap-2">
          {STEPS.map((st, idx) => {
            const done = idx <= activeIdx;
            return (
              <li key={st.key} className="inline-flex items-center gap-1">
                <CheckCircle2
                  className={`h-3.5 w-3.5 ${done ? 'text-[#16A34A]' : 'text-slate-300'}`}
                />
                <span className={done ? 'font-semibold text-[#17212B]' : 'text-[#64748B]'}>
                  {st.label}
                </span>
              </li>
            );
          })}
        </ol>
      )}

      {order.cancellable && (
        <div className="mt-3">
          <button
            type="button"
            disabled={cancelling}
            onClick={async () => {
              setCancelling(true);
              try {
                const upd = await api.cancelOrder(order.order_id);
                setOrder(upd);
                setConnMode('terminal');
              } catch (err) {
                onError?.(err instanceof ApiError ? err.message : 'Cannot cancel order.');
              } finally {
                setCancelling(false);
              }
            }}
            className="rounded-xl border border-red-200 bg-white px-3 py-1.5 text-xs font-semibold text-[#DC2626] hover:bg-red-50 disabled:opacity-50"
          >
            {cancelling ? 'Cancelling…' : 'Cancel Order'}
          </button>
        </div>
      )}
    </div>
  );
};
