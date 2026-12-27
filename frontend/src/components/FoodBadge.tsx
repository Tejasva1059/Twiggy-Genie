import React from 'react';

export const DietIndicator: React.FC<{ diet?: string; jain?: boolean }> = ({ diet, jain }) => {
  const isVeg = diet === 'veg' || diet === 'jain';
  const isEgg = diet === 'egg' || diet === 'eggetarian';
  const color = isVeg ? '#16A34A' : isEgg ? '#D97706' : '#DC2626';
  const label = jain ? 'Jain' : isVeg ? 'Veg' : isEgg ? 'Egg' : 'Non-Veg';

  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B]" title={label}>
      <span
        className="inline-flex h-3.5 w-3.5 items-center justify-center rounded-[3px] border"
        style={{ borderColor: color }}
        aria-hidden="true"
      >
        <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: color }} />
      </span>
      <span>{label}</span>
    </span>
  );
};

export const DishIllustration: React.FC<{ cuisine?: string }> = ({ cuisine }) => {
  return (
    <div
      className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-orange-50 text-[#FC641B] border border-orange-100"
      title={cuisine ? `${cuisine} (illustrative icon)` : 'Illustrative dish icon'}
      aria-hidden="true"
    >
      <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="1.8">
        <path d="M4 13h16a7 7 0 0 1-14 0H4z" />
        <path d="M8 9c0-1.5 1-2 1-3.5M12 8.5c0-1.5 1-2 1-3.5M16 9c0-1.5 1-2 1-3.5" strokeLinecap="round" />
        <path d="M6 20h12" strokeLinecap="round" />
      </svg>
    </div>
  );
};
