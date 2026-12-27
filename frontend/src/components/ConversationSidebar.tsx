import React, { useState } from 'react';
import {
  Check,
  Edit2,
  LogOut,
  MessageSquare,
  Package,
  Plus,
  Search,
  Sliders,
  Trash2,
  User,
  Users,
  X,
} from 'lucide-react';
import { ConversationInfo } from '../types';
import { BrandLogo } from './BrandLogo';

interface ConversationSidebarProps {
  conversations: ConversationInfo[];
  activeId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onOpenOrders: () => void;
  onOpenGroups: () => void;
  onOpenSettings: (tab: 'profile' | 'preferences') => void;
  onLogout: (all?: boolean) => void;
  onCloseMobile?: () => void;
}

export const ConversationSidebar: React.FC<ConversationSidebarProps> = ({
  conversations,
  activeId,
  onSelect,
  onNew,
  onRename,
  onDelete,
  onOpenOrders,
  onOpenGroups,
  onOpenSettings,
  onLogout,
  onCloseMobile,
}) => {
  const [search, setSearch] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState('');

  const filtered = conversations.filter((c) =>
    c.title.toLowerCase().includes(search.trim().toLowerCase())
  );

  const commitRename = async (id: string) => {
    const trimmed = draftTitle.trim();
    setEditingId(null);
    if (trimmed) {
      await onRename(id, trimmed);
    }
  };

  return (
    <aside
      aria-label="Conversations and navigation"
      className="flex h-full flex-col bg-white border-r border-slate-200"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5">
        <BrandLogo size="sm" />
        {onCloseMobile && (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation"
            className="rounded-lg p-1 text-[#64748B] hover:bg-slate-100 lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      <div className="p-3 space-y-2.5">
        <button
          type="button"
          onClick={onNew}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#FC641B] px-3 py-2 text-xs font-semibold text-white transition-colors hover:bg-[#E55510] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B]"
        >
          <Plus className="h-4 w-4" />
          <span>New Conversation</span>
        </button>

        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search conversations…"
            aria-label="Search conversations"
            className="w-full rounded-xl border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-3 text-xs text-[#17212B] focus:border-[#FC641B] focus:bg-white focus:outline-none"
          />
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-2.5 pb-2">
        {filtered.length === 0 ? (
          <p className="px-2 py-6 text-center text-xs text-[#64748B]">No conversations yet</p>
        ) : (
          <ul className="space-y-1">
            {filtered.map((conv) => {
              const isActive = conv.conversation_id === activeId;
              const isEditing = editingId === conv.conversation_id;
              return (
                <li
                  key={conv.conversation_id}
                  className={`group flex items-center gap-1 rounded-xl px-2.5 py-2 text-xs transition-colors ${
                    isActive
                      ? 'bg-orange-50 text-[#FC641B] font-semibold'
                      : 'text-[#17212B] hover:bg-slate-100'
                  }`}
                >
                  {isEditing ? (
                    <div className="flex flex-1 items-center gap-1">
                      <input
                        type="text"
                        value={draftTitle}
                        onChange={(e) => setDraftTitle(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') commitRename(conv.conversation_id);
                          if (e.key === 'Escape') setEditingId(null);
                        }}
                        autoFocus
                        className="w-full rounded border border-[#FC641B] bg-white px-1.5 py-0.5 text-xs text-[#17212B] focus:outline-none"
                      />
                      <button
                        type="button"
                        onClick={() => commitRename(conv.conversation_id)}
                        aria-label="Save title"
                        className="p-0.5 text-[#16A34A]"
                      >
                        <Check className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => onSelect(conv.conversation_id)}
                        className="flex flex-1 items-center gap-2 truncate text-left"
                      >
                        <MessageSquare className="h-3.5 w-3.5 shrink-0 opacity-70" />
                        <span className="truncate">{conv.title}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingId(conv.conversation_id);
                          setDraftTitle(conv.title);
                        }}
                        aria-label={`Rename ${conv.title}`}
                        className="opacity-0 group-hover:opacity-100 focus:opacity-100 rounded p-1 text-[#64748B] hover:text-[#17212B]"
                      >
                        <Edit2 className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onDelete(conv.conversation_id)}
                        aria-label={`Delete ${conv.title}`}
                        className="opacity-0 group-hover:opacity-100 focus:opacity-100 rounded p-1 text-[#64748B] hover:text-[#DC2626]"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="border-t border-slate-200 p-2.5 space-y-1 text-xs">
        <button
          type="button"
          onClick={onOpenGroups}
          className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 font-semibold text-[#FC641B] hover:bg-orange-50"
        >
          <Users className="h-4 w-4" />
          <span>Group Order</span>
        </button>
        <button
          type="button"
          onClick={onOpenOrders}
          className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 font-medium text-[#17212B] hover:bg-slate-100"
        >
          <Package className="h-4 w-4 text-[#64748B]" />
          <span>Order History & Tracking</span>
        </button>
        <button
          type="button"
          onClick={() => onOpenSettings('preferences')}
          className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 font-medium text-[#17212B] hover:bg-slate-100"
        >
          <Sliders className="h-4 w-4 text-[#64748B]" />
          <span>Saved Preferences</span>
        </button>
        <button
          type="button"
          onClick={() => onOpenSettings('profile')}
          className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 font-medium text-[#17212B] hover:bg-slate-100"
        >
          <User className="h-4 w-4 text-[#64748B]" />
          <span>Profile & Guardrails</span>
        </button>
        <div className="flex items-center gap-1 pt-1">
          <button
            type="button"
            onClick={() => onLogout(false)}
            className="flex flex-1 items-center gap-2 rounded-xl px-3 py-2 font-medium text-[#DC2626] hover:bg-red-50"
          >
            <LogOut className="h-4 w-4" />
            <span>Logout</span>
          </button>
          <button
            type="button"
            onClick={() => onLogout(true)}
            title="Logout all sessions"
            className="rounded-xl px-2.5 py-2 text-[11px] font-medium text-[#64748B] hover:bg-slate-100 hover:text-[#DC2626]"
          >
            All
          </button>
        </div>
      </div>
    </aside>
  );
};
