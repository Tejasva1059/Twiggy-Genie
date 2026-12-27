import React from 'react';
import { Clock, Flame, Plus, Star, Info } from 'lucide-react';
import { Dish } from '../types';
import { formatInr, spiceLabel } from '../utils/format';
import { DietIndicator, DishIllustration } from './FoodBadge';

interface DishCardProps {
  dish: Dish;
  position?: number;
  adding?: boolean;
  hasActiveGroup?: boolean;
  onAdd: (dish: Dish) => void;
  onAddToGroup?: (dish: Dish) => void;
  onInspect: (dish: Dish) => void;
}

export const DishCard: React.FC<DishCardProps> = ({
  dish,
  position,
  adding,
  hasActiveGroup,
  onAdd,
  onAddToGroup,
  onInspect,
}) => {
  const eta = dish.delivery_eta_minutes ?? dish.eta ?? 30;

  return (
    <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-3.5 shadow-sm transition-shadow hover:shadow-md">
      <div>
        <div className="flex items-start gap-3">
          <DishIllustration cuisine={dish.cuisine} />
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 min-w-0">
                {position !== undefined && (
                  <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-orange-100 text-[11px] font-bold text-[#FC641B]">
                    {position}
                  </span>
                )}
                <h4 className="truncate text-sm font-semibold text-[#17212B]" title={dish.name}>
                  {dish.name}
                </h4>
              </div>
              <span className="shrink-0 text-sm font-bold text-[#17212B]">{formatInr(dish.price)}</span>
            </div>

            <p className="mt-0.5 truncate text-xs text-[#64748B]" title={dish.restaurant}>
              {dish.restaurant}
              {dish.restaurant_rating ? ` · ${dish.restaurant_rating}★` : ''}
            </p>

            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[#64748B]">
              <DietIndicator diet={dish.diet} jain={dish.jain_friendly} />
              <span className="inline-flex items-center gap-1">
                <Star className="h-3 w-3 fill-amber-400 text-amber-400" />
                {dish.rating}
              </span>
              <span className="inline-flex items-center gap-1">
                <Clock className="h-3 w-3" />
                {eta} min
              </span>
              <span className="inline-flex items-center gap-1">
                <Flame className="h-3 w-3 text-[#FC641B]" />
                {spiceLabel(dish.spice)}
              </span>
            </div>
          </div>
        </div>

        {dish.allergens.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1">
            {dish.allergens.map((a) => (
              <span
                key={a}
                className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-800 border border-amber-200"
              >
                Contains {a}
              </span>
            ))}
          </div>
        )}

        {dish.recommendation_reason && (
          <p className="mt-2 text-[11px] leading-snug text-[#64748B] line-clamp-2">
            {dish.recommendation_reason}
          </p>
        )}
      </div>

      <div className="mt-3 flex items-center gap-2 pt-2 border-t border-slate-100">
        <button
          type="button"
          onClick={() => onInspect(dish)}
          className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-[#64748B] hover:bg-slate-50 hover:text-[#17212B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B]"
        >
          <Info className="h-3.5 w-3.5" />
          <span>Details</span>
        </button>
        <div className="ml-auto flex items-center gap-1.5">
          {hasActiveGroup && onAddToGroup && (
            <button
              type="button"
              disabled={adding}
              onClick={() => onAddToGroup(dish)}
              className="inline-flex items-center gap-1 rounded-xl border border-[#FC641B] bg-orange-50 px-2.5 py-1.5 text-xs font-semibold text-[#FC641B] hover:bg-orange-100 disabled:opacity-60"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Group</span>
            </button>
          )}
          <button
            type="button"
            disabled={adding}
            onClick={() => onAdd(dish)}
            className="inline-flex items-center gap-1 rounded-xl bg-[#FC641B] px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-[#E55510] disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B]"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Add</span>
          </button>
        </div>
      </div>
    </div>
  );
};
