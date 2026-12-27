import React from 'react';
import { Minus, Plus, ShoppingBag, Trash2, ShieldCheck, Clock, ArrowRight, X } from 'lucide-react';
import { Cart, Profile } from '../types';
import { formatInr } from '../utils/format';
import { DietIndicator } from './FoodBadge';

interface CartSidebarProps {
  cart: Cart | null;
  profile: Profile | null;
  loading?: boolean;
  mutating?: boolean;
  onUpdateQty: (dishId: string, newQty: number) => void;
  onClearCart: () => void;
  onReviewOrder: () => void;
  onCloseMobile?: () => void;
}

export const CartSidebar: React.FC<CartSidebarProps> = ({
  cart,
  profile,
  loading,
  mutating,
  onUpdateQty,
  onClearCart,
  onReviewOrder,
  onCloseMobile,
}) => {
  const items = cart?.items ?? [];
  const total = cart?.total ?? 0;
  const remaining = cart?.remaining_budget ?? (profile ? Math.max(0, profile.budget - total) : 0);

  return (
    <aside
      aria-label="Shopping cart"
      className="flex h-full flex-col bg-white border-l border-slate-200"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5">
        <div className="flex items-center gap-2">
          <ShoppingBag className="h-4 w-4 text-[#FC641B]" />
          <h2 className="text-sm font-bold text-[#17212B]">Live Cart</h2>
          {items.length > 0 && (
            <span className="rounded-full bg-orange-100 px-2 py-0.5 text-[11px] font-bold text-[#FC641B]">
              {Object.values(cart?.quantities || {}).reduce((a, b) => a + b, 0)}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {items.length > 0 && (
            <button
              type="button"
              disabled={mutating}
              onClick={onClearCart}
              className="text-xs font-medium text-[#DC2626] hover:underline disabled:opacity-50"
            >
              Clear
            </button>
          )}
          {onCloseMobile && (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="Close cart"
              className="rounded-lg p-1 text-[#64748B] hover:bg-slate-100 lg:hidden"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {profile && (
        <div className="border-b border-slate-100 bg-slate-50/70 px-4 py-2.5 text-[11px] text-[#64748B]">
          <div className="flex items-center gap-1.5 font-medium text-[#17212B]">
            <ShieldCheck className="h-3.5 w-3.5 text-[#16A34A]" />
            <span>
              Guardrails: <span className="uppercase">{profile.diet}</span> · Budget{' '}
              {formatInr(profile.budget)}
            </span>
          </div>
          {profile.allergens.length > 0 && (
            <div className="mt-0.5 truncate">Excluding: {profile.allergens.join(', ')}</div>
          )}
        </div>
      )}

      <div className="flex-1 overflow-y-auto px-4 py-3">
        {loading ? (
          <div className="py-12 text-center text-xs text-[#64748B]">Loading cart…</div>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-14 text-center">
            <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-[#64748B]">
              <ShoppingBag className="h-5 w-5" />
            </div>
            <p className="text-sm font-semibold text-[#17212B]">Your cart is empty</p>
            <p className="mt-1 max-w-[200px] text-xs text-[#64748B]">
              Ask Twiggy Genie for recommendations or click Add on any dish card.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {cart?.restaurant_name && (
              <div className="rounded-xl bg-orange-50/70 px-3 py-2 text-xs">
                <div className="font-semibold text-[#17212B]">{cart.restaurant_name}</div>
                {cart.estimated_delivery_time ? (
                  <div className="mt-0.5 flex items-center gap-1 text-[#64748B]">
                    <Clock className="h-3 w-3" />
                    <span>Est. delivery {cart.estimated_delivery_time} min</span>
                  </div>
                ) : null}
              </div>
            )}

            <ul className="space-y-2.5">
              {items.map((item) => {
                const qty = cart?.quantities[item.dish_id] ?? 1;
                const lineTotal = cart?.line_totals?.[item.dish_id] ?? item.price * qty;
                return (
                  <li
                    key={item.dish_id}
                    className="rounded-xl border border-slate-200 p-3 text-xs"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="font-semibold text-[#17212B] break-words">{item.name}</div>
                        <div className="mt-0.5 flex items-center gap-2">
                          <DietIndicator diet={item.diet} jain={item.jain_friendly} />
                          <span className="text-[#64748B]">{formatInr(item.price)} each</span>
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={mutating}
                        onClick={() => onUpdateQty(item.dish_id, 0)}
                        aria-label={`Remove ${item.name}`}
                        className="rounded p-1 text-[#64748B] hover:bg-red-50 hover:text-[#DC2626] disabled:opacity-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>

                    <div className="mt-2.5 flex items-center justify-between">
                      <div className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-50">
                        <button
                          type="button"
                          disabled={mutating}
                          onClick={() => onUpdateQty(item.dish_id, qty - 1)}
                          aria-label={`Decrease ${item.name} quantity`}
                          className="px-2 py-1 text-[#17212B] hover:bg-slate-200/70 disabled:opacity-50 rounded-l-lg"
                        >
                          <Minus className="h-3 w-3" />
                        </button>
                        <span className="px-2.5 font-semibold text-[#17212B]" data-testid="cart-item-qty">{qty}</span>
                        <button
                          type="button"
                          disabled={mutating}
                          onClick={() => onUpdateQty(item.dish_id, qty + 1)}
                          aria-label={`Increase ${item.name} quantity`}
                          className="px-2 py-1 text-[#17212B] hover:bg-slate-200/70 disabled:opacity-50 rounded-r-lg"
                        >
                          <Plus className="h-3 w-3" />
                        </button>
                      </div>
                      <span className="font-bold text-[#17212B]">{formatInr(lineTotal)}</span>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>

      <div className="border-t border-slate-200 bg-white p-4 space-y-2.5">
        <div className="flex items-center justify-between text-xs text-[#64748B]">
          <span>Remaining budget</span>
          <span className="font-semibold text-[#16A34A]">{formatInr(remaining)}</span>
        </div>
        <div className="flex items-center justify-between text-sm font-bold text-[#17212B]">
          <span>Total payable</span>
          <span>{formatInr(total)}</span>
        </div>
        <button
          type="button"
          disabled={items.length === 0 || mutating}
          onClick={onReviewOrder}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#FC641B] px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-[#E55510] disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B]"
        >
          <span>Review Order</span>
          <ArrowRight className="h-4 w-4" />
        </button>
      </div>
    </aside>
  );
};
