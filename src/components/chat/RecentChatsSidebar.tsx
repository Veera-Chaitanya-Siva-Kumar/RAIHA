"use client";

import React from "react";
import { FileText, MessageCircle, X } from "lucide-react";
import type { ChatConversation } from "@/types";

interface RecentChatsSidebarProps {
  conversations: ChatConversation[];
  activeId: string;
  onSelect: (id: string) => void;
  onClose: () => void;
}

export function RecentChatsSidebar({
  conversations,
  activeId,
  onSelect,
  onClose,
}: RecentChatsSidebarProps) {
  return (
    <div className="flex h-full w-full flex-col border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] p-4 lg:w-[270px] lg:shrink-0 lg:border-b-0 lg:border-r">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
          Recent Chats
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="Hide recent chats"
          className="rounded-lg p-1 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-1.5 overflow-y-auto pr-0.5">
        {conversations.map((conv) => {
          const isActive = conv.id === activeId;
          return (
            <button
              key={conv.id}
              type="button"
              onClick={() => onSelect(conv.id)}
              className={`flex w-full items-start gap-3 rounded-xl px-3 py-3 text-left transition-colors cursor-pointer ${
                isActive
                  ? "border border-[var(--border-default)] bg-[var(--bg-hover)]/90"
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
                <p
                  className={`truncate text-[13px] ${
                    isActive
                      ? "font-medium text-[var(--text-strong)]"
                      : "font-normal text-[var(--text-secondary)]"
                  }`}
                >
                  {conv.title}
                </p>
                <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  {conv.lastActivity}
                </p>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
