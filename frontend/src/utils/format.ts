export const TOOL_LABELS: Record<string, string> = {
  search_restaurants: 'Searching eligible restaurants & dishes',
  get_menu: 'Fetching restaurant menu',
  add_to_cart: 'Updating your cart',
  view_cart: 'Checking your cart',
  preview_order: 'Preparing order preview',
  place_order: 'Placing your order',
  track_order: 'Tracking live order status',
  cancel_order: 'Processing order cancellation',
};

export function formatInr(amount: number): string {
  return `₹${amount.toLocaleString('en-IN')}`;
}

export function formatTime(epochSeconds: number): string {
  const d = new Date(epochSeconds * 1000);
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function formatDateTime(epochSeconds: number): string {
  const d = new Date(epochSeconds * 1000);
  return d.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function spiceLabel(level: number): string {
  if (level <= 1) return 'Mild';
  if (level === 2) return 'Medium';
  if (level === 3) return 'Spicy';
  return 'Extra Spicy';
}

export function escapeHtml(input: string): string {
  return input
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Lightweight, XSS-safe markdown-to-HTML formatter for assistant messages.
 * Escapes all raw HTML first before applying bold, italic, inline code, and lists.
 */
export function renderSafeMarkdown(raw: string): string {
  const escaped = escapeHtml(raw);
  const lines = escaped.split('\n');
  const out: string[] = [];
  let inList = false;

  for (const line of lines) {
    const formatted = line
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code class="rounded bg-slate-100 px-1 py-0.5 text-xs font-mono">$1</code>');

    if (/^\s*[-*]\s+/.test(formatted)) {
      if (!inList) {
        out.push('<ul class="my-1.5 list-disc space-y-1 pl-5">');
        inList = true;
      }
      out.push(`<li>${formatted.replace(/^\s*[-*]\s+/, '')}</li>`);
    } else {
      if (inList) {
        out.push('</ul>');
        inList = false;
      }
      if (formatted.trim() === '') {
        out.push('<div class="h-2"></div>');
      } else {
        out.push(`<p class="leading-relaxed">${formatted}</p>`);
      }
    }
  }
  if (inList) out.push('</ul>');
  return out.join('');
}
