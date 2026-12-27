import {
  Cart,
  ChatMessageItem,
  ConversationInfo,
  GroupCheckoutPreview,
  GroupOrderView,
  GroupPlaceOrderResponse,
  Order,
  Preferences,
  Profile,
  ProfileUpdateResponse,
} from '../types';

const API_BASE = import.meta.env.VITE_API_BASE_URL || '';

export class ApiError extends Error {
  status: number;
  code?: string;
  details?: Record<string, unknown>;

  constructor(message: string, status: number, code?: string, details?: Record<string, unknown>) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function getStoredToken(): string | null {
  return sessionStorage.getItem('twiggy_token');
}

export function setStoredToken(token: string | null): void {
  if (token) {
    sessionStorage.setItem('twiggy_token', token);
  } else {
    sessionStorage.removeItem('twiggy_token');
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(init.headers || {});
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  if (init.body && typeof init.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  const text = await res.text();
  let data: Record<string, unknown> = {};
  if (text) {
    try {
      data = JSON.parse(text) as Record<string, unknown>;
    } catch {
      data = { error: text };
    }
  }
  if (!res.ok) {
    const msg =
      (typeof data.error === 'string' && data.error) ||
      (typeof data.detail === 'string' && data.detail) ||
      `Request failed (${res.status})`;
    throw new ApiError(
      msg,
      res.status,
      typeof data.code === 'string' ? data.code : undefined,
      typeof data.details === 'object' && data.details !== null
        ? (data.details as Record<string, unknown>)
        : undefined
    );
  }
  return data as T;
}

export const api = {
  // Auth
  signup: (payload: {
    email: string;
    password: string;
    city: string;
    address: string;
    diet: string;
    allergens: string[];
    budget: number;
  }) =>
    request<{ token: string; user_id: number }>('/api/signup', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  login: (payload: { email: string; password: string }) =>
    request<{ token: string; user_id: number }>('/api/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  createDemoToken: (payload: {
    diet: string;
    allergens: string[];
    city: string;
    budget: number;
  }) =>
    request<{ token: string }>('/api/eval/token', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  logout: () => request<{ ok: boolean }>('/api/logout', { method: 'POST' }),
  logoutAll: () => request<{ ok: boolean }>('/api/logout-all', { method: 'POST' }),

  // Profile & Preferences
  getProfile: () => request<Profile>('/api/profile'),
  updateProfile: (patch: Partial<Profile>) =>
    request<ProfileUpdateResponse>('/api/profile', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),

  getPreferences: () => request<Preferences>('/api/preferences'),
  updatePreferences: (patch: Partial<Preferences>) =>
    request<Preferences>('/api/preferences', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  clearPreferences: () => request<{ cleared: boolean }>('/api/preferences', { method: 'DELETE' }),

  // Conversations
  createConversation: (title = 'New Conversation') =>
    request<ConversationInfo>('/api/conversations', {
      method: 'POST',
      body: JSON.stringify({ title }),
    }),
  listConversations: (limit = 30, offset = 0) =>
    request<{ conversations: ConversationInfo[]; total: number }>(
      `/api/conversations?limit=${limit}&offset=${offset}`
    ),
  getConversationMessages: (conversationId: string, limit = 60, offset = 0) =>
    request<{ conversation_id: string; messages: ChatMessageItem[]; total: number }>(
      `/api/conversations/${encodeURIComponent(conversationId)}/messages?limit=${limit}&offset=${offset}`
    ),
  renameConversation: (conversationId: string, title: string) =>
    request<ConversationInfo>(`/api/conversations/${encodeURIComponent(conversationId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    }),
  deleteConversation: (conversationId: string) =>
    request<{ deleted: boolean }>(`/api/conversations/${encodeURIComponent(conversationId)}`, {
      method: 'DELETE',
    }),

  // Cart & Orders
  viewCart: () => request<Cart>('/api/view_cart', { method: 'POST' }),
  addToCart: (params: {
    dish_id: string;
    quantity: number;
    mode?: 'add' | 'set';
    replace_id?: string;
  }) => {
    const qs = new URLSearchParams({
      dish_id: params.dish_id,
      quantity: String(params.quantity),
      mode: params.mode || 'add',
    });
    if (params.replace_id) qs.set('replace_id', params.replace_id);
    return request<Cart>(`/api/add_to_cart?${qs.toString()}`, { method: 'POST' });
  },
  addBatchToCart: (items: Array<{ dish_id: string; quantity: number }>) =>
    request<Cart>('/api/add_to_cart', {
      method: 'POST',
      body: JSON.stringify(items),
    }),
  clearCart: () => request<Cart>('/api/cart/clear', { method: 'POST' }),
  previewOrder: () => request<Cart>('/api/preview_order', { method: 'POST' }),
  placeOrder: (confirmation_id: string) =>
    request<Order>('/api/place_order', {
      method: 'POST',
      body: JSON.stringify({ confirmation_id }),
    }),
  listOrders: (limit = 25, offset = 0) =>
    request<{ orders: Order[]; total: number }>(`/api/orders?limit=${limit}&offset=${offset}`),
  trackOrder: (orderId: string) =>
    request<Order>(`/api/orders/${encodeURIComponent(orderId)}`),
  cancelOrder: (orderId: string) =>
    request<Order>(`/api/cancel_order?order_id=${encodeURIComponent(orderId)}`, {
      method: 'POST',
    }),

  // Chat acknowledgement
  ackPrompt: (prompt_id: string, conversation_id: string) =>
    request<{ ok: boolean; prompt_id: string; conversation_id: string; acknowledged: boolean }>(
      '/api/chat/ack',
      {
        method: 'POST',
        body: JSON.stringify({ prompt_id, conversation_id }),
      }
    ),

  // Group Ordering
  createGroup: (payload: { name: string; group_budget: number; max_participants?: number }) =>
    request<{
      group: GroupOrderView;
      invite_id: string;
      invite_token: string;
      invite_url: string;
    }>('/api/groups', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listGroups: () => request<GroupOrderView[]>('/api/groups'),
  getGroup: (groupId: string) =>
    request<GroupOrderView>(`/api/groups/${encodeURIComponent(groupId)}`),
  joinGroup: (invite_token: string) =>
    request<GroupOrderView>('/api/groups/join', {
      method: 'POST',
      body: JSON.stringify({ invite_token }),
    }),
  createGroupInvite: (groupId: string, max_participants = 10) =>
    request<{ invite_id: string; invite_token: string; invite_url: string; expires_at: number }>(
      `/api/groups/${encodeURIComponent(groupId)}/invitations`,
      {
        method: 'POST',
        body: JSON.stringify({ max_participants }),
      }
    ),
  revokeGroupInvite: (groupId: string, inviteId: string) =>
    request<GroupOrderView>(
      `/api/groups/${encodeURIComponent(groupId)}/invitations/${encodeURIComponent(inviteId)}`,
      { method: 'DELETE' }
    ),
  mutateGroupCart: (
    groupId: string,
    payload: {
      dish_id: string;
      quantity: number;
      mode?: 'add' | 'set';
      item_id?: number;
      intended_uid?: number;
      is_shared?: boolean;
      shared_with?: number[];
      expected_version?: number;
    }
  ) =>
    request<GroupOrderView>(`/api/groups/${encodeURIComponent(groupId)}/cart`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  lockGroup: (groupId: string, locked: boolean) =>
    request<GroupOrderView>(`/api/groups/${encodeURIComponent(groupId)}/lock`, {
      method: 'POST',
      body: JSON.stringify({ locked }),
    }),
  updateGroupBudget: (groupId: string, group_budget: number) =>
    request<GroupOrderView>(`/api/groups/${encodeURIComponent(groupId)}/budget`, {
      method: 'PATCH',
      body: JSON.stringify({ group_budget }),
    }),
  removeGroupMember: (groupId: string, memberUid: number) =>
    request<GroupOrderView>(
      `/api/groups/${encodeURIComponent(groupId)}/members/${memberUid}`,
      { method: 'DELETE' }
    ),
  leaveGroup: (groupId: string) =>
    request<{ left: boolean }>(`/api/groups/${encodeURIComponent(groupId)}/leave`, {
      method: 'POST',
    }),
  cancelGroup: (groupId: string) =>
    request<GroupOrderView>(`/api/groups/${encodeURIComponent(groupId)}/cancel`, {
      method: 'POST',
    }),
  previewGroupOrder: (groupId: string) =>
    request<GroupCheckoutPreview>(`/api/groups/${encodeURIComponent(groupId)}/preview`, {
      method: 'POST',
    }),
  placeGroupOrder: (groupId: string, confirmation_id: string) =>
    request<GroupPlaceOrderResponse>(
      `/api/groups/${encodeURIComponent(groupId)}/place_order`,
      {
        method: 'POST',
        body: JSON.stringify({ confirmation_id }),
      }
    ),
};

export interface ChatStreamCallbacks {
  signal?: AbortSignal;
  onEvent: (ev: Record<string, unknown>) => void;
}

export async function streamChat(
  payload: { text: string; conversation_id?: string | null; prompt_id?: string | null },
  { signal, onEvent }: ChatStreamCallbacks
): Promise<void> {
  const token = getStoredToken();
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
    signal,
  });

  if (!res.ok || !res.body) {
    const errText = await res.text().catch(() => '');
    let msg = `Chat error (${res.status})`;
    try {
      const parsed = JSON.parse(errText) as { error?: string };
      if (parsed.error) msg = parsed.error;
    } catch {
      if (errText) msg = errText;
    }
    throw new ApiError(msg, res.status);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  let doneReading = false;
  while (!doneReading) {
    const { value, done } = await reader.read();
    if (done) {
      doneReading = true;
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      const jsonStr = line.startsWith('data:') ? line.slice(5).trim() : line;
      if (!jsonStr || jsonStr === '[DONE]') continue;
      try {
        const parsed = JSON.parse(jsonStr) as Record<string, unknown>;
        onEvent(parsed);
      } catch {
        // Ignore partial or malformed keepalive lines
      }
    }
  }

  if (buffer.trim()) {
    const line = buffer.trim();
    const jsonStr = line.startsWith('data:') ? line.slice(5).trim() : line;
    if (jsonStr && jsonStr !== '[DONE]') {
      try {
        onEvent(JSON.parse(jsonStr) as Record<string, unknown>);
      } catch {
        // Ignore trailing partial line
      }
    }
  }
}
