import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  Check,
  Copy,
  MapPin,
  Menu,
  Mic,
  MicOff,
  PanelLeftClose,
  PanelRightClose,
  RotateCcw,
  Send,
  ShoppingBag,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { api, ApiError, getStoredToken, setStoredToken, streamChat } from './api/client';
import { useSpeech } from './hooks/useSpeech';
import { AuthView } from './components/AuthView';
import { CartSidebar } from './components/CartSidebar';
import { ConfirmationCard } from './components/ConfirmationCard';
import { ConversationSidebar } from './components/ConversationSidebar';
import { DishCard } from './components/DishCard';
import { DishDetailModal } from './components/DishDetailModal';
import { GroupOrderModal } from './components/GroupOrderModal';
import { OrdersModal } from './components/OrdersModal';
import { OrderTrackingCard } from './components/OrderTrackingCard';
import { SettingsModal } from './components/SettingsModal';
import { ToolTrace } from './components/ToolTrace';
import {
  Cart,
  ConfirmationActionType,
  ConfirmationPrompt,
  ConversationInfo,
  Dish,
  GroupOrderView,
  Order,
  Preferences,
  Profile,
  ToolTraceStep,
  UIMessage,
} from './types';
import { formatInr, formatTime, renderSafeMarkdown, TOOL_LABELS } from './utils/format';

const SUGGESTION_CHIPS = [
  'Something spicy under ₹300',
  'Vegetarian food in 30 minutes',
  'Jain-friendly lunch',
  'Show me desserts',
  'Something less spicy',
  'Recommend my usual',
  'Quick dinner options',
  'Kuch tasty dikhao',
];

function isAffirmativeText(text: string): boolean {
  const t = text.trim().toLowerCase();
  return ['yes', 'y', 'haan', 'haanji', 'haa', 'ok', 'confirm', 'place order', 'order kar do', 'kar do'].includes(
    t
  );
}

export function App() {
  const [token, setToken] = useState<string | null>(() => getStoredToken());
  const [sessionExpired, setSessionExpired] = useState(false);

  const [profile, setProfile] = useState<Profile | null>(null);
  const [preferences, setPreferences] = useState<Preferences | null>(null);
  const [cart, setCart] = useState<Cart | null>(null);
  const [conversations, setConversations] = useState<ConversationInfo[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UIMessage[]>([]);
  const [pendingPrompt, setPendingPrompt] = useState<ConfirmationPrompt | null>(null);

  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [cartMutating, setCartMutating] = useState(false);
  const [toast, setToast] = useState<{ type: 'error' | 'info'; text: string } | null>(null);

  const [showLeftDesktop, setShowLeftDesktop] = useState(true);
  const [showRightDesktop, setShowRightDesktop] = useState(true);
  const [mobileLeftOpen, setMobileLeftOpen] = useState(false);
  const [mobileRightOpen, setMobileRightOpen] = useState(false);

  const [ordersOpen, setOrdersOpen] = useState(false);
  const [groupsOpen, setGroupsOpen] = useState(false);
  const [groups, setGroups] = useState<GroupOrderView[]>([]);
  const [activeGroupId, setActiveGroupId] = useState<string | null>(null);
  const [joinError, setJoinError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<'profile' | 'preferences'>('profile');
  const [inspectDish, setInspectDish] = useState<Dish | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);

  const speech = useSpeech();
  const { stopListening, stopSpeaking } = speech;
  const abortRef = useRef<AbortController | null>(null);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);

  const showToast = useCallback((text: string, type: 'error' | 'info' = 'error') => {
    setToast({ type, text });
  }, []);

  const invalidateActiveConfirmations = useCallback((reason: string, onlyPromptId?: string) => {
    setPendingPrompt((prev) => {
      if (!prev) return null;
      if (onlyPromptId && prev.prompt_id !== onlyPromptId) return prev;
      return null;
    });
    setMessages((prev) =>
      prev.map((m) => {
        if (!m.confirmation || m.confirmation.consumed || m.confirmation.expired) return m;
        if (onlyPromptId && m.confirmation.prompt_id !== onlyPromptId) return m;
        return {
          ...m,
          confirmation: {
            ...m.confirmation,
            expired: true,
            invalidatedReason: reason,
          },
        };
      })
    );
  }, []);

  useEffect(() => {
    if (!pendingPrompt?.expires_at || pendingPrompt.consumed || pendingPrompt.expired) return;
    const msLeft = pendingPrompt.expires_at * 1000 - Date.now();
    if (msLeft <= 0) {
      invalidateActiveConfirmations('Confirmation expired. Please request a new preview.', pendingPrompt.prompt_id);
      return;
    }
    const timer = window.setTimeout(() => {
      invalidateActiveConfirmations('Confirmation expired. Please request a new preview.', pendingPrompt.prompt_id);
    }, msLeft);
    return () => window.clearTimeout(timer);
  }, [pendingPrompt, invalidateActiveConfirmations]);

  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(null), 5000);
    return () => window.clearTimeout(id);
  }, [toast]);

  const resetAccountState = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    stopListening();
    stopSpeaking();
    sessionStorage.removeItem('twiggy_active_conv');
    setStreaming(false);
    setProfile(null);
    setPreferences(null);
    setCart(null);
    setConversations([]);
    setActiveConvId(null);
    setMessages([]);
    setPendingPrompt(null);
    setInspectDish(null);
    setOrdersOpen(false);
    setGroupsOpen(false);
    setGroups([]);
    setActiveGroupId(null);
    setSettingsOpen(false);
  }, [stopListening, stopSpeaking]);

  const handleAuthError = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        setStoredToken(null);
        setToken(null);
        setSessionExpired(true);
        resetAccountState();
        return true;
      }
      return false;
    },
    [resetAccountState]
  );

  const refreshCart = useCallback(async () => {
    try {
      const c = await api.viewCart();
      setCart(c);
    } catch (err) {
      handleAuthError(err);
    }
  }, [handleAuthError]);

  const loadConversationMessages = useCallback(
    async (convId: string) => {
      try {
        const res = await api.getConversationMessages(convId, 60, 0);
        setMessages(
          res.messages.map((m) => ({
            id: `hist-${m.id}`,
            role: m.role,
            content: m.content,
            createdAt: m.created_at,
            trackedOrderId:
              m.role === 'assistant' && m.metadata && typeof m.metadata.order_id === 'string'
                ? m.metadata.order_id
                : undefined,
          }))
        );
        setActiveConvId(convId);
        setPendingPrompt(null);
        sessionStorage.setItem('twiggy_active_conv', convId);
      } catch (err) {
        if (handleAuthError(err)) return;
        setActiveConvId(null);
        setMessages([]);
        sessionStorage.removeItem('twiggy_active_conv');
      }
    },
    [handleAuthError]
  );

  // Bootstrap authenticated session
  useEffect(() => {
    if (!token) return;
    let cancelled = false;

    (async () => {
      try {
        const [prof, prefs, c, convList, grpList] = await Promise.all([
          api.getProfile(),
          api.getPreferences(),
          api.viewCart(),
          api.listConversations(30, 0),
          api.listGroups().catch(() => [] as GroupOrderView[]),
        ]);
        if (cancelled) return;
        setProfile(prof);
        setPreferences(prefs);
        setCart(c);
        setConversations(convList.conversations);
        setGroups(grpList);
        if (grpList.length > 0) setActiveGroupId(grpList[0].group_id);

        // Handle ?join_group=<token> invitation URL after authentication
        const params = new URLSearchParams(window.location.search);
        const joinTok = params.get('join_group') || sessionStorage.getItem('twiggy_pending_join');
        if (joinTok) {
          sessionStorage.removeItem('twiggy_pending_join');
          window.history.replaceState({}, '', window.location.pathname);
          try {
            const joined = await api.joinGroup(joinTok);
            if (!cancelled) {
              setGroups((prev) => [joined, ...prev.filter((g) => g.group_id !== joined.group_id)]);
              setActiveGroupId(joined.group_id);
              setGroupsOpen(true);
              showToast(`Joined group "${joined.name}"`, 'info');
            }
          } catch (jErr) {
            if (!cancelled) {
              setJoinError(jErr instanceof ApiError ? jErr.message : 'Invitation is invalid or expired.');
            }
          }
        }

        const savedConv = sessionStorage.getItem('twiggy_active_conv');
        if (savedConv && convList.conversations.some((x) => x.conversation_id === savedConv)) {
          await loadConversationMessages(savedConv);
        } else if (convList.conversations.length > 0) {
          setActiveConvId(convList.conversations[0].conversation_id);
          await loadConversationMessages(convList.conversations[0].conversation_id);
        } else {
          const created = await api.createConversation('New Conversation');
          if (cancelled) return;
          setConversations([created]);
          setActiveConvId(created.conversation_id);
          sessionStorage.setItem('twiggy_active_conv', created.conversation_id);
        }
      } catch (err) {
        if (!cancelled && !handleAuthError(err)) {
          showToast(err instanceof ApiError ? err.message : 'Failed to load workspace.');
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [token, handleAuthError, loadConversationMessages, showToast]);

  const scrollToBottom = useCallback(() => {
    const el = chatScrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, []);

  useEffect(() => {
    scrollToBottom();
  }, [messages, scrollToBottom]);

  const handleAuthenticated = (newToken: string) => {
    resetAccountState();
    setSessionExpired(false);
    setStoredToken(newToken);
    setToken(newToken);
  };

  const handleLogout = async (all = false) => {
    try {
      if (all) await api.logoutAll();
      else await api.logout();
    } catch {
      // Clear local session regardless
    }
    setStoredToken(null);
    setToken(null);
    setSessionExpired(false);
    resetAccountState();
  };

  const handleNewConversation = async () => {
    try {
      const created = await api.createConversation('New Conversation');
      setConversations((prev) => [created, ...prev]);
      setActiveConvId(created.conversation_id);
      setMessages([]);
      setPendingPrompt(null);
      sessionStorage.setItem('twiggy_active_conv', created.conversation_id);
      setMobileLeftOpen(false);
    } catch (err) {
      if (!handleAuthError(err)) {
        showToast('Could not create a new conversation.');
      }
    }
  };

  const sendMessage = async (
    rawText: string,
    overridePrompt?: { prompt_id: string; conversation_id: string }
  ) => {
    const text = rawText.trim();
    if (!text || streaming) return;

    let convId = overridePrompt?.conversation_id || activeConvId;
    if (!convId) {
      try {
        const created = await api.createConversation(text.slice(0, 40));
        convId = created.conversation_id;
        setConversations((prev) => [created, ...prev]);
        setActiveConvId(convId);
        sessionStorage.setItem('twiggy_active_conv', convId);
      } catch (err) {
        if (!handleAuthError(err)) showToast('Unable to start conversation.');
        return;
      }
    }

    const userMsg: UIMessage = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: text,
      createdAt: Date.now() / 1000,
    };
    const asstId = `a-${Date.now()}`;
    const asstMsg: UIMessage = {
      id: asstId,
      role: 'assistant',
      content: '',
      createdAt: Date.now() / 1000,
      tools: [],
      recommendations: [],
      streaming: true,
    };

    setMessages((prev) => [...prev, userMsg, asstMsg]);
    setInput('');
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    // Attach prompt_id when clicking confirm or typing an affirmative reply to an acknowledged prompt
    const isExpiredNow =
      pendingPrompt?.expires_at !== undefined && Date.now() / 1000 >= pendingPrompt.expires_at;
    const promptIdToSend =
      overridePrompt?.prompt_id ??
      (pendingPrompt &&
      pendingPrompt.acknowledged &&
      !pendingPrompt.consumed &&
      !pendingPrompt.expired &&
      !isExpiredNow &&
      isAffirmativeText(text)
        ? pendingPrompt.prompt_id
        : null);

    let receivedReply = false;
    let finalReplyText = '';
    let pendingConfirmationEvent: ConfirmationPrompt | null = null;
    let streamedConvId = convId;

    try {
      await streamChat(
        {
          text,
          conversation_id: convId,
          prompt_id: promptIdToSend,
        },
        {
          signal: controller.signal,
          onEvent: (ev) => {
            if (typeof ev.conversation_id === 'string') {
              streamedConvId = ev.conversation_id;
              setActiveConvId(streamedConvId);
              sessionStorage.setItem('twiggy_active_conv', streamedConvId);
            }

            if (typeof ev.tool === 'string') {
              const tName = ev.tool;
              const step: ToolTraceStep = {
                id: `${tName}-${Date.now()}-${Math.random()}`,
                name: tName,
                label: TOOL_LABELS[tName] || tName,
                status: 'running',
                startedAt: Date.now(),
              };
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === asstId ? { ...m, tools: [...(m.tools || []), step] } : m
                )
              );
            }

            if (typeof ev.tool_done === 'string') {
              const tName = ev.tool_done;
              setMessages((prev) =>
                prev.map((m) => {
                  if (m.id !== asstId) return m;
                  const tools = (m.tools || []).map((t) =>
                    t.name === tName && t.status === 'running'
                      ? { ...t, status: 'completed' as const, durationMs: Date.now() - t.startedAt }
                      : t
                  );
                  return { ...m, tools };
                })
              );
            }

            if (typeof ev.text_chunk === 'string') {
              const chunk = ev.text_chunk;
              setMessages((prev) =>
                prev.map((m) => (m.id === asstId ? { ...m, content: m.content + chunk } : m))
              );
            }

            if (ev.recommendation_results && typeof ev.recommendation_results === 'object') {
              const recObj = ev.recommendation_results as { items?: Dish[] };
              if (Array.isArray(recObj.items)) {
                setMessages((prev) =>
                  prev.map((m) => (m.id === asstId ? { ...m, recommendations: recObj.items } : m))
                );
              }
            }

            if (ev.cart_updated) {
              refreshCart();
              invalidateActiveConfirmations('Cart changed. Please request a new preview.');
            }

            const confPayload = (ev.confirmation_required ||
              ev.order_confirmation_required ||
              ev.budget_approval_required ||
              ev.high_value_confirmation_required ||
              ev.cancellation_confirmation_required) as Record<string, unknown> | undefined;

            if (confPayload && typeof confPayload.prompt_id === 'string') {
              invalidateActiveConfirmations('Superseded by a newer preview.');
              const cartSummary =
                typeof confPayload.cart_summary === 'object' && confPayload.cart_summary !== null
                  ? (confPayload.cart_summary as Record<string, unknown>)
                  : undefined;
              const resolvedTotal =
                typeof confPayload.total === 'number'
                  ? confPayload.total
                  : typeof cartSummary?.total === 'number'
                  ? cartSummary.total
                  : undefined;
              const rawAction = String(confPayload.action_type || confPayload.action || '');
              let mappedAction: ConfirmationActionType = 'place_order';
              if (ev.high_value_confirmation_required || rawAction === 'HIGH_VALUE_CONFIRMATION') {
                mappedAction = 'high_value_stage2';
              } else if (ev.budget_approval_required || rawAction === 'BUDGET_APPROVAL') {
                mappedAction = 'budget_approval';
              } else if (ev.cancellation_confirmation_required || rawAction === 'CANCELLATION_CONFIRMATION') {
                mappedAction = 'cancel_order';
              }
              const requiresSecond = Boolean(
                confPayload.requires_second_confirmation ??
                  cartSummary?.requires_second_confirmation ??
                  (resolvedTotal !== undefined && resolvedTotal > 2000)
              );
              pendingConfirmationEvent = {
                prompt_id: confPayload.prompt_id,
                conversation_id:
                  typeof confPayload.conversation_id === 'string'
                    ? confPayload.conversation_id
                    : streamedConvId,
                action: mappedAction,
                requires_second_confirmation: requiresSecond,
                total: resolvedTotal,
                expires_at:
                  typeof confPayload.expires_at === 'number' ? confPayload.expires_at : undefined,
                acknowledged: false,
                consumed: false,
                expired: false,
              };
            }

            if (typeof ev.reply === 'string') {
              receivedReply = true;
              const finalReply = ev.reply;
              finalReplyText = finalReply;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === asstId
                    ? {
                        ...m,
                        content: finalReply,
                        streaming: false,
                        confirmation: pendingConfirmationEvent || m.confirmation,
                      }
                    : m
                )
              );
            }

            if (ev.order_placed) {
              const placedPayload =
                typeof ev.order_placed === 'object' && ev.order_placed !== null
                  ? (ev.order_placed as { order_id?: string })
                  : {};
              const placedOrderId =
                typeof placedPayload.order_id === 'string' ? placedPayload.order_id : undefined;
              refreshCart();
              setPendingPrompt((p) =>
                p && promptIdToSend && p.prompt_id === promptIdToSend
                  ? { ...p, consumed: true }
                  : null
              );
              setMessages((prev) =>
                prev.map((m) => {
                  if (m.id === asstId && placedOrderId) {
                    return { ...m, trackedOrderId: placedOrderId };
                  }
                  if (
                    m.confirmation &&
                    promptIdToSend &&
                    m.confirmation.prompt_id === promptIdToSend &&
                    !m.confirmation.expired &&
                    !m.confirmation.invalidatedReason
                  ) {
                    return { ...m, confirmation: { ...m.confirmation, consumed: true } };
                  }
                  return m;
                })
              );
            }

            if (typeof ev.error === 'string') {
              const errMsg = ev.error;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === asstId
                    ? { ...m, content: errMsg, streaming: false, error: true }
                    : m
                )
              );
            }
          },
        }
      );

      // Acknowledge confirmation ONLY after complete reply stream finished cleanly
      if (receivedReply && pendingConfirmationEvent) {
        const conf: ConfirmationPrompt = pendingConfirmationEvent;
        try {
          await api.ackPrompt(conf.prompt_id, conf.conversation_id);
          const acked = { ...conf, acknowledged: true };
          setPendingPrompt(acked);
          setMessages((prev) =>
            prev.map((m) => (m.id === asstId ? { ...m, confirmation: acked } : m))
          );
        } catch {
          showToast('Could not verify confirmation prompt delivery. Please request preview again.');
        }
      }
      if (receivedReply && speech.autoSpeak && finalReplyText) {
        speech.speak(asstId, finalReplyText);
      }

      // Refresh conversation title/timestamp
      api
        .listConversations(30, 0)
        .then((r) => setConversations(r.conversations))
        .catch(() => {});
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === asstId
              ? {
                  ...m,
                  content: m.content || 'Response generation stopped.',
                  streaming: false,
                }
              : m
          )
        );
      } else if (!handleAuthError(err)) {
        const msg = err instanceof ApiError ? err.message : 'Network error while contacting Genie.';
        setMessages((prev) =>
          prev.map((m) => (m.id === asstId ? { ...m, content: msg, streaming: false, error: true } : m))
        );
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
      refreshCart();
    }
  };

  const handleAddDish = async (dish: Dish) => {
    setCartMutating(true);
    try {
      const updated = await api.addToCart({ dish_id: dish.dish_id, quantity: 1, mode: 'add' });
      setCart(updated);
      invalidateActiveConfirmations('Cart changed. Please request a new preview.');
      showToast(`Added ${dish.name} to cart.`, 'info');
    } catch (err) {
      if (!handleAuthError(err)) {
        showToast(err instanceof ApiError ? err.message : 'Could not add dish.');
      }
    } finally {
      setCartMutating(false);
    }
  };

  const handleUpdateQty = async (dishId: string, newQty: number) => {
    setCartMutating(true);
    try {
      const updated = await api.addToCart({
        dish_id: dishId,
        quantity: Math.max(0, newQty),
        mode: 'set',
      });
      setCart(updated);
      invalidateActiveConfirmations('Cart changed. Please request a new preview.');
    } catch (err) {
      if (!handleAuthError(err)) {
        showToast(err instanceof ApiError ? err.message : 'Could not update cart.');
      }
    } finally {
      setCartMutating(false);
    }
  };

  const handleClearCart = async () => {
    setCartMutating(true);
    try {
      const updated = await api.clearCart();
      setCart(updated);
      invalidateActiveConfirmations('Cart changed. Please request a new preview.');
    } catch (err) {
      if (!handleAuthError(err)) {
        showToast('Could not clear cart.');
      }
    } finally {
      setCartMutating(false);
    }
  };

  const handleReorder = async (order: Order) => {
    const items = order.cart.items.map((d) => ({
      dish_id: d.dish_id,
      quantity: order.cart.quantities[d.dish_id] ?? 1,
    }));
    setCartMutating(true);
    try {
      await api.clearCart();
      const updated = await api.addBatchToCart(items);
      setCart(updated);
      invalidateActiveConfirmations('Cart changed. Please request a new preview.');
      showToast('Items added to cart. Click Review Order to preview before placing.', 'info');
    } finally {
      setCartMutating(false);
    }
  };

  // Preserve ?join_group=<token> across auth screen
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const tok = params.get('join_group');
    if (tok && !token) {
      sessionStorage.setItem('twiggy_pending_join', tok);
    }
  }, [token]);

  if (!token) {
    return <AuthView sessionExpired={sessionExpired} onAuthenticated={handleAuthenticated} />;
  }

  const activeGroup = groups.find((g) => g.group_id === activeGroupId) || groups.find((g) => g.status === 'OPEN') || null;

  const hasHistory = (preferences?.derived_from_history?.order_count ?? 0) > 0;
  const visibleChips = hasHistory
    ? SUGGESTION_CHIPS
    : SUGGESTION_CHIPS.filter((c) => c !== 'Recommend my usual');

  return (
    <div className="flex h-screen w-full overflow-hidden bg-[#F8F9FB] text-[#17212B]">
      {/* Desktop Left Sidebar */}
      {showLeftDesktop && (
        <div className="hidden w-64 shrink-0 lg:block">
          <ConversationSidebar
            conversations={conversations}
            activeId={activeConvId}
            onSelect={loadConversationMessages}
            onNew={handleNewConversation}
            onRename={async (id, title) => {
              const upd = await api.renameConversation(id, title);
              setConversations((prev) =>
                prev.map((c) => (c.conversation_id === id ? upd : c))
              );
            }}
            onDelete={async (id) => {
              await api.deleteConversation(id);
              setConversations((prev) => prev.filter((c) => c.conversation_id !== id));
              if (activeConvId === id) {
                setActiveConvId(null);
                setMessages([]);
                setPendingPrompt(null);
              }
            }}
            onOpenOrders={() => setOrdersOpen(true)}
            onOpenGroups={() => setGroupsOpen(true)}
            onOpenSettings={(tab) => {
              setSettingsTab(tab);
              setSettingsOpen(true);
            }}
            onLogout={handleLogout}
          />
        </div>
      )}

      {/* Mobile Left Drawer */}
      {mobileLeftOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="w-72 max-w-[85vw] bg-white shadow-xl">
            <ConversationSidebar
              conversations={conversations}
              activeId={activeConvId}
              onSelect={(id) => {
                loadConversationMessages(id);
                setMobileLeftOpen(false);
              }}
              onNew={handleNewConversation}
              onRename={async (id, title) => {
                const upd = await api.renameConversation(id, title);
                setConversations((prev) =>
                  prev.map((c) => (c.conversation_id === id ? upd : c))
                );
              }}
              onDelete={async (id) => {
                await api.deleteConversation(id);
                setConversations((prev) => prev.filter((c) => c.conversation_id !== id));
                if (activeConvId === id) {
                  setActiveConvId(null);
                  setMessages([]);
                }
              }}
              onOpenOrders={() => {
                setMobileLeftOpen(false);
                setOrdersOpen(true);
              }}
              onOpenGroups={() => {
                setMobileLeftOpen(false);
                setGroupsOpen(true);
              }}
              onOpenSettings={(tab) => {
                setMobileLeftOpen(false);
                setSettingsTab(tab);
                setSettingsOpen(true);
              }}
              onLogout={handleLogout}
              onCloseMobile={() => setMobileLeftOpen(false)}
            />
          </div>
          <div
            className="flex-1 bg-slate-900/40"
            onClick={() => setMobileLeftOpen(false)}
            aria-hidden="true"
          />
        </div>
      )}

      {/* Centre Chat Panel */}
      <main className="flex min-w-0 flex-1 flex-col">
        {/* Top Bar */}
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <button
              type="button"
              onClick={() => setMobileLeftOpen(true)}
              aria-label="Open menu"
              className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100 lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            <button
              type="button"
              onClick={() => setShowLeftDesktop((s) => !s)}
              aria-label="Toggle conversations sidebar"
              className="hidden rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100 lg:inline-flex"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
            <div className="flex items-center gap-1.5 truncate text-xs">
              <MapPin className="h-4 w-4 shrink-0 text-[#FC641B]" />
              <span className="font-semibold text-[#17212B]">
                {profile?.city || 'Bengaluru'}
              </span>
              {profile?.address && (
                <span className="hidden truncate text-[#64748B] sm:inline">
                  — {profile.address}
                </span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setMobileRightOpen(true)}
              aria-label="Open cart"
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-[#17212B] lg:hidden"
            >
              <ShoppingBag className="h-4 w-4 text-[#FC641B]" />
              <span>{formatInr(cart?.total ?? 0)}</span>
            </button>
            <button
              type="button"
              onClick={() => setShowRightDesktop((s) => !s)}
              aria-label="Toggle cart sidebar"
              className="hidden rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100 lg:inline-flex"
            >
              <PanelRightClose className="h-4 w-4" />
            </button>
          </div>
        </header>

        {/* Toast Notification */}
        {toast && (
          <div
            role="status"
            className={`mx-4 mt-3 rounded-xl border px-4 py-2.5 text-xs font-medium shadow-sm ${
              toast.type === 'error'
                ? 'border-red-200 bg-red-50 text-[#DC2626]'
                : 'border-green-200 bg-green-50 text-[#16A34A]'
            }`}
          >
            {toast.text}
          </div>
        )}

        {joinError && (
          <div
            role="alert"
            className="mx-4 mt-3 flex items-center justify-between rounded-xl border border-red-200 bg-red-50 px-4 py-2.5 text-xs font-medium text-[#DC2626]"
          >
            <span>Group Invitation Error: {joinError}</span>
            <button type="button" onClick={() => setJoinError(null)} className="font-bold hover:underline">
              Dismiss
            </button>
          </div>
        )}

        {/* Messages / Welcome */}
        <div
          ref={chatScrollRef}
          onScroll={(e) => {
            const el = e.currentTarget;
            setShowScrollBottom(el.scrollHeight - el.scrollTop - el.clientHeight > 120);
          }}
          className="relative flex-1 overflow-y-auto px-4 py-6 sm:px-6"
        >
          {messages.length === 0 ? (
            <div className="mx-auto flex max-w-2xl flex-col items-center justify-center py-10 text-center">
              <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-orange-100 text-[#FC641B]">
                <Sparkles className="h-7 w-7" />
              </div>
              <h1 className="text-2xl font-bold tracking-tight text-[#17212B]">
                What are you craving today?
              </h1>
              <p className="mt-2 max-w-md text-sm text-[#64748B]">
                Ask in English or Hinglish. Twiggy Genie respects your{' '}
                <strong className="text-[#17212B] uppercase">{profile?.diet || 'veg'}</strong>{' '}
                diet, allergen exclusions, and {formatInr(profile?.budget ?? 500)} budget.
              </p>

              <div className="mt-6 flex flex-wrap justify-center gap-2">
                {visibleChips.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    onClick={() => sendMessage(chip)}
                    className="rounded-full border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-[#17212B] shadow-sm transition-colors hover:border-[#FC641B] hover:text-[#FC641B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B]"
                  >
                    {chip}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-5">
              {messages.map((msg, idx) => (
                <div
                  key={msg.id}
                  className={`flex flex-col ${
                    msg.role === 'user' ? 'items-end' : 'items-start'
                  }`}
                >
                  <div
                    className={`max-w-[90%] rounded-2xl px-4 py-3 text-sm sm:max-w-[82%] ${
                      msg.role === 'user'
                        ? 'bg-[#17212B] text-white'
                        : msg.error
                        ? 'border border-red-200 bg-red-50 text-[#DC2626]'
                        : 'border border-slate-200 bg-white text-[#17212B] shadow-sm'
                    }`}
                  >
                    {msg.role === 'assistant' && msg.tools && msg.tools.length > 0 && (
                      <ToolTrace steps={msg.tools} />
                    )}

                    {msg.role === 'user' ? (
                      <p className="whitespace-pre-wrap leading-relaxed">{msg.content}</p>
                    ) : (
                      <div
                        className="space-y-1 text-sm"
                        dangerouslySetInnerHTML={{
                          __html: msg.content
                            ? renderSafeMarkdown(msg.content)
                            : '<span class="text-[#64748B]">Thinking…</span>',
                        }}
                      />
                    )}

                    {msg.recommendations && msg.recommendations.length > 0 && (
                      <div className="mt-3 grid gap-3 sm:grid-cols-2">
                        {msg.recommendations.map((dish, i) => (
                          <DishCard
                            key={`${dish.dish_id}-${i}`}
                            dish={dish}
                            position={dish.index ?? i + 1}
                            adding={cartMutating}
                            hasActiveGroup={Boolean(activeGroup && activeGroup.status === 'OPEN')}
                            onAdd={handleAddDish}
                            onAddToGroup={async (d) => {
                              if (!activeGroup) return;
                              try {
                                const upd = await api.mutateGroupCart(activeGroup.group_id, {
                                  dish_id: d.dish_id,
                                  quantity: 1,
                                  mode: 'add',
                                  expected_version: activeGroup.cart_version,
                                });
                                setGroups((prev) =>
                                  prev.map((g) => (g.group_id === upd.group_id ? upd : g))
                                );
                                showToast(`Added ${d.name} to group "${upd.name}"`, 'info');
                              } catch (err) {
                                showToast(err instanceof ApiError ? err.message : 'Could not add to group.');
                              }
                            }}
                            onInspect={setInspectDish}
                          />
                        ))}
                      </div>
                    )}

                    {msg.confirmation && (
                      <ConfirmationCard
                        prompt={msg.confirmation}
                        busy={streaming}
                        onConfirm={(p) => {
                          if (p.consumed || p.expired || p.invalidatedReason || !p.acknowledged) return;
                          sendMessage('Yes', {
                            prompt_id: p.prompt_id,
                            conversation_id: p.conversation_id,
                          });
                        }}
                        onDecline={(p) => {
                          if (p.consumed || p.expired || p.invalidatedReason || !p.acknowledged) return;
                          invalidateActiveConfirmations(
                            'Confirmation declined. Please request a new preview.',
                            p.prompt_id
                          );
                          sendMessage('No, cancel this confirmation', {
                            prompt_id: p.prompt_id,
                            conversation_id: p.conversation_id,
                          });
                        }}
                      />
                    )}
                    {msg.trackedOrderId && (
                      <OrderTrackingCard
                        orderId={msg.trackedOrderId}
                        onStatusAnnouncement={(txt) => {
                          if (speech.autoSpeak) {
                            speech.speak(`track-${msg.trackedOrderId}`, txt);
                          }
                        }}
                        onError={(errMsg) => showToast(errMsg)}
                      />
                    )}
                  </div>

                  <div className="mt-1 flex items-center gap-2 px-1 text-[11px] text-[#64748B]">
                    <span>{formatTime(msg.createdAt)}</span>
                    {msg.role === 'assistant' && msg.content && !msg.streaming && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            navigator.clipboard?.writeText(msg.content);
                            setCopiedId(msg.id);
                            window.setTimeout(() => setCopiedId(null), 1500);
                          }}
                          aria-label="Copy response"
                          className="inline-flex items-center gap-1 hover:text-[#17212B]"
                        >
                          {copiedId === msg.id ? (
                            <Check className="h-3 w-3 text-[#16A34A]" />
                          ) : (
                            <Copy className="h-3 w-3" />
                          )}
                        </button>
                        {speech.ttsSupported && (
                          <button
                            type="button"
                            onClick={() =>
                              speech.speakingId === msg.id
                                ? speech.stopSpeaking()
                                : speech.speak(msg.id, msg.content)
                            }
                            aria-label={
                              speech.speakingId === msg.id ? 'Stop speaking' : 'Read aloud'
                            }
                            className="inline-flex items-center gap-1 hover:text-[#FC641B]"
                          >
                            {speech.speakingId === msg.id ? (
                              <VolumeX className="h-3 w-3 text-[#FC641B]" />
                            ) : (
                              <Volume2 className="h-3 w-3" />
                            )}
                          </button>
                        )}
                      </>
                    )}
                    {msg.role === 'assistant' && msg.error && idx > 0 && (
                      <button
                        type="button"
                        onClick={() => {
                          const prevUser = messages[idx - 1];
                          if (prevUser?.role === 'user') sendMessage(prevUser.content);
                        }}
                        className="inline-flex items-center gap-1 text-[#FC641B] hover:underline"
                      >
                        <RotateCcw className="h-3 w-3" />
                        <span>Retry</span>
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {showScrollBottom && (
            <button
              type="button"
              onClick={scrollToBottom}
              aria-label="Scroll to latest message"
              className="sticky bottom-3 left-1/2 -translate-x-1/2 rounded-full border border-slate-200 bg-white p-2 text-[#17212B] shadow-md hover:bg-slate-50"
            >
              <ArrowDown className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Composer */}
        <footer className="border-t border-slate-200 bg-white px-4 py-3 sm:px-6">
          {(speech.listening || speech.interimTranscript || speech.voiceError) && (
            <div className="mx-auto mb-2 max-w-3xl">
              {speech.voiceError ? (
                <div
                  role="alert"
                  className="flex items-center justify-between rounded-xl border border-red-200 bg-red-50 px-3 py-1.5 text-xs text-[#DC2626]"
                >
                  <span>{speech.voiceError}</span>
                  <button
                    type="button"
                    onClick={() => speech.setVoiceError(null)}
                    aria-label="Dismiss voice error"
                    className="ml-2 font-semibold hover:underline"
                  >
                    Dismiss
                  </button>
                </div>
              ) : (
                <div
                  role="status"
                  className="flex items-center gap-2 rounded-xl border border-orange-200 bg-orange-50 px-3 py-1.5 text-xs text-[#17212B]"
                >
                  <span className="h-2 w-2 animate-ping rounded-full bg-[#FC641B]" />
                  <span className="font-semibold text-[#FC641B]">Listening ({speech.speechLang})…</span>
                  {speech.interimTranscript && (
                    <span className="truncate text-[#64748B]">{speech.interimTranscript}</span>
                  )}
                </div>
              )}
            </div>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (speech.listening) speech.stopListening();
              sendMessage(input);
            }}
            className="mx-auto flex max-w-3xl items-center gap-1.5 sm:gap-2"
          >
            <button
              type="button"
              onClick={() =>
                speech.setSpeechLang(speech.speechLang === 'en-IN' ? 'hi-IN' : 'en-IN')
              }
              aria-label="Toggle voice language"
              title={`Voice language: ${speech.speechLang}`}
              className="shrink-0 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2.5 text-[11px] font-bold text-[#17212B] hover:border-[#FC641B]"
            >
              {speech.speechLang === 'en-IN' ? 'EN' : 'HI'}
            </button>

            {speech.ttsSupported && (
              <button
                type="button"
                aria-pressed={speech.autoSpeak}
                onClick={() => {
                  const next = !speech.autoSpeak;
                  speech.setAutoSpeak(next);
                  if (!next) speech.stopSpeaking();
                }}
                aria-label={speech.autoSpeak ? 'Disable automatic speech' : 'Enable automatic speech'}
                title={speech.autoSpeak ? 'Auto-speak ON' : 'Auto-speak OFF'}
                className={`shrink-0 rounded-xl border p-2.5 transition-colors ${
                  speech.autoSpeak
                    ? 'border-[#FC641B] bg-orange-50 text-[#FC641B]'
                    : 'border-slate-200 bg-slate-50 text-[#64748B] hover:text-[#17212B]'
                }`}
              >
                {speech.autoSpeak ? (
                  <Volume2 className="h-4 w-4" />
                ) : (
                  <VolumeX className="h-4 w-4" />
                )}
              </button>
            )}

            <button
              type="button"
              onClick={() => {
                if (speech.listening) {
                  speech.stopListening();
                } else {
                  speech.startListening((transcript) => {
                    setInput((prev) => (prev ? `${prev.trim()} ${transcript}` : transcript));
                  });
                }
              }}
              aria-label={speech.listening ? 'Stop voice input' : 'Start voice input'}
              title={
                speech.sttSupported
                  ? speech.listening
                    ? 'Stop listening'
                    : 'Speak your order (editable before sending)'
                  : 'Voice input unsupported in this browser'
              }
              className={`shrink-0 rounded-xl border p-2.5 transition-colors ${
                speech.listening
                  ? 'border-[#FC641B] bg-[#FC641B] text-white animate-pulse'
                  : 'border-slate-200 bg-slate-50 text-[#64748B] hover:border-[#FC641B] hover:text-[#FC641B]'
              }`}
            >
              {speech.listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
            </button>

            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask or speak (e.g. Spicy veg under ₹300, or 'Make it two')…"
              aria-label="Chat message"
              className="min-w-0 flex-1 rounded-xl border border-slate-200 bg-[#F8F9FB] px-3.5 py-2.5 text-sm text-[#17212B] focus:border-[#FC641B] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#FC641B]/20"
            />
            {streaming ? (
              <button
                type="button"
                onClick={() => abortRef.current?.abort()}
                aria-label="Stop generating"
                className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-slate-800 px-3.5 py-2.5 text-xs font-semibold text-white hover:bg-slate-900"
              >
                <Square className="h-3.5 w-3.5 fill-current" />
                <span>Stop</span>
              </button>
            ) : (
              <button
                type="submit"
                disabled={!input.trim()}
                aria-label="Send message"
                className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-[#FC641B] px-3.5 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-[#E55510] disabled:opacity-50"
              >
                <Send className="h-4 w-4" />
                <span className="hidden sm:inline">Send</span>
              </button>
            )}
          </form>
        </footer>
      </main>

      {/* Desktop Right Cart Sidebar */}
      {showRightDesktop && (
        <div className="hidden w-80 shrink-0 lg:block">
          <CartSidebar
            cart={cart}
            profile={profile}
            mutating={cartMutating}
            onUpdateQty={handleUpdateQty}
            onClearCart={handleClearCart}
            onReviewOrder={() => sendMessage('Preview my order')}
          />
        </div>
      )}

      {/* Mobile Right Cart Drawer */}
      {mobileRightOpen && (
        <div className="fixed inset-0 z-40 flex justify-end lg:hidden">
          <div
            className="flex-1 bg-slate-900/40"
            onClick={() => setMobileRightOpen(false)}
            aria-hidden="true"
          />
          <div className="w-80 max-w-[90vw] bg-white shadow-xl">
            <CartSidebar
              cart={cart}
              profile={profile}
              mutating={cartMutating}
              onUpdateQty={handleUpdateQty}
              onClearCart={handleClearCart}
              onReviewOrder={() => {
                setMobileRightOpen(false);
                sendMessage('Preview my order');
              }}
              onCloseMobile={() => setMobileRightOpen(false)}
            />
          </div>
        </div>
      )}

      {/* Modals */}
      <OrdersModal
        open={ordersOpen}
        onClose={() => setOrdersOpen(false)}
        onReorder={handleReorder}
        onError={(msg) => showToast(msg)}
      />

      <GroupOrderModal
        open={groupsOpen}
        groups={groups}
        activeGroupId={activeGroupId}
        onSelectGroup={(id) => setActiveGroupId(id)}
        onGroupsChanged={(list) => setGroups(list)}
        onClose={() => setGroupsOpen(false)}
        onToast={showToast}
      />

      <SettingsModal
        open={settingsOpen}
        initialTab={settingsTab}
        profile={profile}
        preferences={preferences}
        onClose={() => setSettingsOpen(false)}
        onProfileUpdated={(p, msg) => {
          setProfile(p);
          refreshCart();
          invalidateActiveConfirmations('Profile changed. Please request a new preview.');
          if (msg) showToast(msg, 'info');
        }}
        onPreferencesUpdated={(prefs) => {
          setPreferences(prefs);
          showToast('Preferences saved.', 'info');
        }}
        onError={(msg) => showToast(msg)}
      />

      <DishDetailModal
        dish={inspectDish}
        onClose={() => setInspectDish(null)}
        onAdd={handleAddDish}
      />
    </div>
  );
}

export default App;
