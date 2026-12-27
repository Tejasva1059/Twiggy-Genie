import React, { useEffect } from 'react';
import { Clock, Flame, Plus, Star, X } from 'lucide-react';
import { Dish } from '../types';
import { formatInr, spiceLabel } from '../utils/format';
import { DietIndicator, DishIllustration } from './FoodBadge';

interface DishDetailModalProps {
  dish: Dish | null;
  onClose: () => void;
  onAdd: (dish: Dish) => void;
}

export const DishDetailModal: React.FC<DishDetailModalProps> = ({ dish, onClose, onAdd }) => {
  useEffect(() => {
    if (!dish) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [dish, onClose]);

  if (!dish) return null;

  const eta = dish.delivery_eta_minutes ?? dish.eta ?? 30;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={dish.name}
    >
      <div className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <DishIllustration cuisine={dish.cuisine} />
            <div>
              <h3 className="text-base font-bold text-[#17212B]">{dish.name}</h3>
              <p className="text-xs text-[#64748B]">
                {dish.restaurant} ({dish.restaurant_id}) · {dish.dish_id}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dish details"
            className="rounded-lg p-1 text-[#64748B] hover:bg-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3 text-xs text-[#64748B]">
          <DietIndicator diet={dish.diet} jain={dish.jain_friendly} />
          <span className="inline-flex items-center gap-1">
            <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />
            Dish {dish.rating}
          </span>
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3.5 w-3.5" />
            {eta} min ETA
          </span>
          <span className="inline-flex items-center gap-1">
            <Flame className="h-3.5 w-3.5 text-[#FC641B]" />
            {spiceLabel(dish.spice)} ({dish.spice}/5)
          </span>
        </div>

        {dish.allergens.length > 0 && (
          <div className="mt-3 rounded-xl bg-amber-50 p-3 text-xs text-amber-900">
            <strong>Allergens:</strong> {dish.allergens.join(', ')}
          </div>
        )}

        {dish.recommendation_reason && (
          <p className="mt-3 text-xs leading-relaxed text-[#64748B]">
            {dish.recommendation_reason}
          </p>
        )}

        <div className="mt-5 flex items-center justify-between border-t border-slate-200 pt-4">
          <span className="text-base font-bold text-[#17212B]">{formatInr(dish.price)}</span>
          <button
            type="button"
            onClick={() => {
              onAdd(dish);
              onClose();
            }}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#FC641B] px-4 py-2 text-xs font-semibold text-white hover:bg-[#E55510]"
          >
            <Plus className="h-4 w-4" />
            <span>Add to Cart</span>
          </button>
        </div>
      </div>
    </div>
  );
};
