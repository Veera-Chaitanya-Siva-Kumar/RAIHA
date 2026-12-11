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
    <div className="flex h-full w-full flex-col border-b border-[#1D2227] bg-[#0B0D10] p-4 lg:w-[270px] lg:shrink-0 lg:border-b-0 lg:border-r">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-[15px] font-semibold text-[#F5F5F5]">
          Recent Chats
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="Hide recent chats"
          className="rounded-lg p-1 text-[#858D96] transition-colors hover:bg-[#15191D] hover:text-[#F5F5F5] cursor-pointer"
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
                  ? "border border-[#2D333B] bg-[#1D2227]/90"
                  : "border border-transparent hover:bg-[#15191D]/70"
              }`}
            >
              <div className="mt-0.5 shrink-0 text-[#B7BDC4]">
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
                      ? "font-medium text-[#FFFFFF]"
                      : "font-normal text-[#D8DDE2]"
                  }`}
                >
                  {conv.title}
                </p>
                <p className="mt-0.5 text-[11px] text-[#858D96]">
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
