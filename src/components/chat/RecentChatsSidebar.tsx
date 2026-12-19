"use client";

import React, { useState } from "react";
import {
  Check,
  FileText,
  MessageCircle,
  Pencil,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";

export interface SidebarConversationSummary {
  id: string;
  title: string;
  lastActivity: string;
  iconKey: "document" | "chat";
  messageCount?: number;
}

interface RecentChatsSidebarProps {
  conversations: SidebarConversationSummary[];
  activeId: string;
  onSelect: (id: string) => void;
  onClose: () => void;
  onNewChat?: () => void;
  searchQuery?: string;
  onSearchChange?: (query: string) => void;
  onRename?: (id: string, title: string) => Promise<void> | void;
  onDelete?: (id: string) => Promise<void> | void;
  headerTitle?: string;
}

export function RecentChatsSidebar({
  conversations,
  activeId,
  onSelect,
  onClose,
  onNewChat,
  searchQuery,
  onSearchChange,
  onRename,
  onDelete,
  headerTitle = "Recent Chats",
}: RecentChatsSidebarProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);

  async function commitRename(id: string) {
    const trimmed = draftTitle.trim();
    if (!trimmed || !onRename) {
      setEditingId(null);
      return;
    }
    setBusyId(id);
    try {
      await onRename(id, trimmed);
    } finally {
      setBusyId(null);
      setEditingId(null);
    }
  }

  async function handleDelete(e: React.MouseEvent, id: string) {
    e.stopPropagation();
    if (!onDelete) return;
    setBusyId(id);
    try {
      await onDelete(id);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="flex h-full w-full flex-col border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] p-4 lg:w-[270px] lg:shrink-0 lg:border-b-0 lg:border-r">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
          {headerTitle}
        </h2>
        <div className="flex items-center gap-1">
          {onNewChat && (
            <button
              type="button"
              onClick={onNewChat}
              title="New conversation"
              aria-label="New conversation"
              data-testid="sidebar-new-chat-btn"
              className="rounded-lg p-1 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <Plus className="h-4 w-4" />
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="Hide recent chats"
            className="rounded-lg p-1 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {onSearchChange !== undefined && (
        <div className="relative mb-3">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
          <input
            type="text"
            value={searchQuery ?? ""}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search conversations..."
            aria-label="Search conversations"
            data-testid="sidebar-chat-search"
            className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] py-1.5 pl-8 pr-7 text-[12px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              aria-label="Clear conversation search"
              className="absolute right-2 top-1/2 -translate-y-1/2 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      )}

      <div className="flex-1 space-y-1.5 overflow-y-auto pr-0.5">
        {conversations.length === 0 ? (
          <p className="px-2 py-4 text-center text-[12px] text-[var(--text-muted)]">
            {searchQuery?.trim()
              ? "No conversations match your search."
              : "No saved conversations yet."}
          </p>
        ) : (
          conversations.map((conv) => {
            const isActive = conv.id === activeId;
            const isEditing = editingId === conv.id;
            const isBusy = busyId === conv.id;

            return (
              <div
                key={conv.id}
                className={`group relative flex w-full items-start gap-2.5 rounded-xl px-3 py-2.5 text-left transition-colors ${
                  isActive
                    ? "border border-[var(--cosmic-rim-active)] bg-[var(--bg-hover)]/90 shadow-[var(--cosmic-glow-soft)]"
                    : "border border-transparent hover:bg-[var(--bg-surface)]/70"
                }`}
              >
                <div className="mt-0.5 shrink-0 text-[var(--text-body)]">
                  {conv.iconKey === "chat" ? (
                    <MessageCircle className="h-4 w-4" />
                  ) : (
                    <FileText className="h-4 w-4" />
                  )}
                </div>

                <div className="min-w-0 flex-1">
                  {isEditing ? (
                    <div className="flex items-center gap-1">
                      <input
                        type="text"
                        value={draftTitle}
                        autoFocus
                        onChange={(e) => setDraftTitle(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void commitRename(conv.id);
                          } else if (e.key === "Escape") {
                            setEditingId(null);
                          }
                        }}
                        aria-label="Edit conversation title"
                        data-testid={`rename-input-${conv.id}`}
                        className="w-full rounded border border-[var(--border-active)] bg-[var(--bg-main)] px-1.5 py-0.5 text-[12.5px] text-[var(--text-primary)] focus:outline-none"
                      />
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => void commitRename(conv.id)}
                        aria-label="Save conversation title"
                        className="rounded p-0.5 text-[#10B981] hover:bg-[var(--bg-surface)] cursor-pointer"
                      >
                        <Check className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingId(null)}
                        aria-label="Cancel rename"
                        className="rounded p-0.5 text-[var(--text-muted)] hover:bg-[var(--bg-surface)] cursor-pointer"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => onSelect(conv.id)}
                      data-testid={`chat-history-item-${conv.id}`}
                      className="w-full text-left cursor-pointer"
                    >
                      <p
                        className={`truncate pr-10 text-[13px] ${
                          isActive
                            ? "font-medium text-[var(--text-strong)]"
                            : "font-normal text-[var(--text-secondary)]"
                        }`}
                      >
                        {conv.title}
                      </p>
                      <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                        {conv.lastActivity}
                        {typeof conv.messageCount === "number" && conv.messageCount > 0
                          ? ` · ${conv.messageCount} msg${conv.messageCount === 1 ? "" : "s"}`
                          : ""}
                      </p>
                    </button>
                  )}
                </div>

                {!isEditing && (onRename || onDelete) && (
                  <div
                    className={`absolute right-2 top-2 flex items-center gap-0.5 transition-opacity ${
                      isActive ? "opacity-100" : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"
                    }`}
                  >
                    {onRename && (
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={(e) => {
                          e.stopPropagation();
                          setDraftTitle(conv.title);
                          setEditingId(conv.id);
                        }}
                        title="Rename conversation"
                        aria-label={`Rename ${conv.title}`}
                        data-testid={`rename-btn-${conv.id}`}
                        className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                    )}
                    {onDelete && (
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={(e) => void handleDelete(e, conv.id)}
                        title="Delete conversation"
                        aria-label={`Delete ${conv.title}`}
                        data-testid={`delete-btn-${conv.id}`}
                        className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-surface)] hover:text-[#EF4444] cursor-pointer"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
