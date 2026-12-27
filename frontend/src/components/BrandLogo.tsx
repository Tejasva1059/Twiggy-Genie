import React from 'react';

export const BrandLogo: React.FC<{ size?: 'sm' | 'md' | 'lg' }> = ({ size = 'md' }) => {
  const dim = size === 'sm' ? 'h-8 w-8' : size === 'lg' ? 'h-12 w-12' : 'h-9 w-9';
  return (
    <div className="flex items-center gap-2.5 select-none">
      <div
        className={`${dim} flex items-center justify-center rounded-xl bg-[#FC641B] text-white shadow-sm`}
        aria-hidden="true"
      >
        {/* Original Twiggy Genie cloche + AI spark SVG */}
        <svg viewBox="0 0 32 32" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2.2">
          <path d="M6 21h20" strokeLinecap="round" />
          <path d="M8 21a8 8 0 0 1 16 0" strokeLinecap="round" />
          <path d="M16 10v3" strokeLinecap="round" />
          <path d="M23.5 6.5l1 2.2 2.2 1-2.2 1-1 2.2-1-2.2-2.2-1 2.2-1 1-2.2z" fill="currentColor" stroke="none" />
        </svg>
      </div>
      <div>
        <div className="font-bold tracking-tight text-[#17212B] leading-tight">Twiggy Genie</div>
        {size !== 'sm' && (
          <div className="text-[11px] font-medium text-[#64748B]">Your personal AI food assistant</div>
        )}
      </div>
    </div>
  );
};
