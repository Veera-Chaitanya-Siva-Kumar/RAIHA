"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  FileText,
  History,
  Paperclip,
  Plus,
  Send,
  Sparkles,
  X,
} from "lucide-react";
import { RaihaMiniMark } from "@/components/brand/RaihaWordmark";
import { MessageBubble } from "@/components/chat/MessageBubble";
import { RecentChatsSidebar } from "@/components/chat/RecentChatsSidebar";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { QUICK_CHAT_ACTIONS } from "@/data/chat";
import { askRagQuestion } from "@/lib/api/rag";
import {
  buildRagAnswerPayload,
  formatRagErrorMessage,
  mapRagResponseToAssistantMessage,
  resolveRagFilterScope,
} from "@/lib/chat/ragChatHelpers";
import type {
  ChatAttachment,
  ChatConversationScope,
  ChatMessage,
} from "@/types";
import { formatFileSize } from "@/utils/format";

export function AIChatView() {
  const { user } = useAuth();
  return <AIChatWorkspace key={user?.id ?? "anon"} />;
}

function AIChatWorkspace() {
  const {
    conversations,
    activeConversationId,
    setActiveConversationId,
    createConversation,
    appendMessage,
    updateMessageFeedback,
    replaceAssistantMessage,
    documents,
    addToast,
  } = useApp();

  const [historyOpen, setHistoryOpen] = useState(true);
  const [input, setInput] = useState("");
  const [generatingConvId, setGeneratingConvId] = useState<string | null>(null);
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [contextPickerOpen, setContextPickerOpen] = useState(false);

  const isGenerating = generatingConvId !== null;

  const fileInputRef = useRef<HTMLInputElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);
  const requestSeqRef = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const inFlightRef = useRef(false);
  const autoTriggeredRef = useRef<Set<string>>(new Set());

  const activeConversation = useMemo(
    () =>
      conversations.find((c) => c.id === activeConversationId) ??
      conversations[0],
    [conversations, activeConversationId]
  );

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      inFlightRef.current = false;
      abortControllerRef.current?.abort();
    };
  }, []);

  const executeRagRequest = useCallback(
    async (params: {
      convId: string;
      question: string;
      scope: ChatConversationScope;
      replaceMessageId?: string;
      retryToastLabel?: string;
    }) => {
      if (inFlightRef.current || generatingConvId !== null) return;
      inFlightRef.current = true;

      const seq = ++requestSeqRef.current;
      const controller = new AbortController();
      abortControllerRef.current = controller;
      setGeneratingConvId(params.convId);

      try {
        const payload = buildRagAnswerPayload({
          question: params.question,
          documentId: params.scope.documentId,
          projectId: params.scope.projectId,
        });
        const response = await askRagQuestion(payload, controller.signal);

        if (
          !mountedRef.current ||
          controller.signal.aborted ||
          requestSeqRef.current !== seq
        ) {
          return;
        }

        const assistantReply = mapRagResponseToAssistantMessage(
          response,
          params.replaceMessageId ?? `msg-a-${Date.now()}`
        );

        if (params.replaceMessageId) {
          replaceAssistantMessage(params.convId, params.replaceMessageId, assistantReply);
        } else {
          appendMessage(params.convId, assistantReply);
        }

        if (params.retryToastLabel) {
          addToast({
            title: params.retryToastLabel,
            variant: "default",
          });
        }
      } catch (err) {
        if (
          !mountedRef.current ||
          controller.signal.aborted ||
          (err instanceof Error && err.name === "AbortError") ||
          requestSeqRef.current !== seq
        ) {
          return;
        }

        const formatted = formatRagErrorMessage(err);
        const errorMessage: ChatMessage = {
          id: params.replaceMessageId ?? `msg-err-${Date.now()}`,
          role: "assistant",
          content: formatted.message,
          timestamp: "Just now",
          feedback: null,
          error: {
            message: formatted.message,
            status: formatted.status,
            retryQuestion: params.question,
            documentId: params.scope.documentId ?? null,
            projectId: params.scope.projectId ?? null,
          },
        };

        if (params.replaceMessageId) {
          replaceAssistantMessage(params.convId, params.replaceMessageId, errorMessage);
        } else {
          appendMessage(params.convId, errorMessage);
        }

        addToast({
          title: "Grounded response failed",
          description: formatted.message,
          variant: "error",
        });
      } finally {
        if (requestSeqRef.current === seq) {
          inFlightRef.current = false;
          abortControllerRef.current = null;
          if (mountedRef.current) {
            setGeneratingConvId(null);
          }
        }
      }
    },
    [addToast, appendMessage, generatingConvId, replaceAssistantMessage]
  );

  // Automatically execute RAG for newly initiated conversations created with an initial prompt
  useEffect(() => {
    const msgs = activeConversation.messages;
    if (msgs.length !== 1 || msgs[0].role !== "user" || isGenerating) return;
    const firstMsg = msgs[0];
    if (autoTriggeredRef.current.has(firstMsg.id)) return;
    autoTriggeredRef.current.add(firstMsg.id);

    void executeRagRequest({
      convId: activeConversation.id,
      question: firstMsg.content,
      scope: {
        documentId: activeConversation.scope?.documentId ?? null,
        projectId: activeConversation.scope?.projectId ?? null,
      },
    });
  }, [activeConversation, executeRagRequest, isGenerating]);

  const sendMessage = useCallback(
    (textOverride?: string) => {
      const content = (textOverride ?? input).trim();
      if (!content || isGenerating || inFlightRef.current) return;

      const convId = activeConversation.id;
      const currentAttachments = [...attachments];
      const scope = resolveRagFilterScope(
        currentAttachments,
        activeConversation.scope
      );

      const userMsg: ChatMessage = {
        id: `msg-u-${Date.now()}`,
        role: "user",
        content,
        timestamp: "Just now",
        attachments: currentAttachments.length > 0 ? currentAttachments : undefined,
      };

      autoTriggeredRef.current.add(userMsg.id);
      appendMessage(convId, userMsg);
      if (!textOverride) setInput("");
      setAttachments([]);
      void executeRagRequest({
        convId,
        question: content,
        scope,
      });
    },
    [
      activeConversation.id,
      activeConversation.scope,
      appendMessage,
      attachments,
      executeRagRequest,
      input,
      isGenerating,
    ]
  );

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeConversation.messages.length, isGenerating]);

  useEffect(() => {
    function handleOutside(e: MouseEvent) {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setContextPickerOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, []);

  function handleFileAttach(files: FileList | null) {
    if (!files || files.length === 0) return;
    const mapped = Array.from(files).map((f) => ({
      name: f.name,
      type: f.type || "file",
      size: formatFileSize(f.size),
    }));
    setAttachments((prev) => [...prev, ...mapped]);
  }

  function handleRegenerate(messageId: string) {
    if (isGenerating || inFlightRef.current) return;
    const idx = activeConversation.messages.findIndex((m) => m.id === messageId);
    const precedingUser = [...activeConversation.messages.slice(0, idx)]
      .reverse()
      .find((m) => m.role === "user");
    if (!precedingUser) return;

    const scope = resolveRagFilterScope(
      precedingUser.attachments ?? [],
      activeConversation.scope
    );

    void executeRagRequest({
      convId: activeConversation.id,
      question: precedingUser.content,
      scope,
      replaceMessageId: messageId,
      retryToastLabel: "Response regenerated",
    });
  }

  function handleRetry(failedMessage: ChatMessage) {
    if (isGenerating || inFlightRef.current) return;
    const idx = activeConversation.messages.findIndex((m) => m.id === failedMessage.id);
    const precedingUser =
      idx >= 0
        ? [...activeConversation.messages.slice(0, idx)]
            .reverse()
            .find((m) => m.role === "user")
        : undefined;
    const question =
      failedMessage.error?.retryQuestion ?? precedingUser?.content;
    if (!question) return;

    const fallbackScope = resolveRagFilterScope(
      precedingUser?.attachments ?? [],
      activeConversation.scope
    );
    const scope: ChatConversationScope = {
      documentId:
        failedMessage.error?.documentId !== undefined
          ? failedMessage.error.documentId
          : fallbackScope.documentId,
      projectId:
        failedMessage.error?.projectId !== undefined
          ? failedMessage.error.projectId
          : fallbackScope.projectId,
    };

    void executeRagRequest({
      convId: activeConversation.id,
      question,
      scope,
      replaceMessageId: failedMessage.id,
    });
  }

  return (
    <div className="flex flex-col gap-5">
      {/* Page Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-[24px] sm:text-[26px] font-semibold tracking-tight text-[#F5F5F5]">
              AI Assistant
            </h1>
            <span className="rounded-md border border-[#252A30] bg-[#101316] px-2 py-0.5 text-[10.5px] font-medium text-[#858D96]">
              Grounded RAG • Phase 3
            </span>
          </div>
          <p className="mt-0.5 text-[13.5px] text-[#858D96]">
            Ask questions, analyze documents, explore code or get intelligent
            insights.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <Button
            variant="primary"
            onClick={() => {
              createConversation();
              setInput("");
              addToast({ title: "Started new chat session", variant: "default" });
            }}
          >
            <Plus className="h-4 w-4" />
            <span>New Chat</span>
          </Button>

          <Button
            variant="secondary"
            onClick={() => setHistoryOpen((prev) => !prev)}
          >
            <History className="h-4 w-4 text-[#B7BDC4]" />
            <span>History</span>
          </Button>
        </div>
      </div>

      {/* Main Split Chat Workspace */}
      <Card className="flex min-h-[580px] lg:h-[calc(100vh-195px)] flex-col overflow-hidden bg-[#0C0E11] lg:flex-row">
        {historyOpen && (
          <RecentChatsSidebar
            conversations={conversations}
            activeId={activeConversation.id}
            onSelect={(id) => setActiveConversationId(id)}
            onClose={() => setHistoryOpen(false)}
          />
        )}

        {/* Right Conversation Workspace */}
        <div className="flex min-w-0 flex-1 flex-col bg-[#0A0C0F]">
          {/* Scrollable Messages */}
          <div className="flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-6">
            {activeConversation.messages.length === 0 ? (
              <div className="flex h-full min-h-[260px] flex-col items-center justify-center text-center px-4">
                <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full border border-[#252A30] bg-[#101316] p-2">
                  <RaihaMiniMark className="w-full h-auto" />
                </div>
                <h3 className="text-base font-semibold text-[#F5F5F5]">
                  Ready to assist with RAIHA
                </h3>
                <p className="mt-1 max-w-md text-xs leading-relaxed text-[#858D96]">
                  Ask a question below, attach a file, or pick one of the quick
                  actions to analyze documents and code.
                </p>
              </div>
            ) : (
              activeConversation.messages.map((msg) => (
                <MessageBubble
                  key={msg.id}
                  message={msg}
                  onCopy={() =>
                    addToast({
                      title: "Copied response to clipboard",
                      variant: "success",
                    })
                  }
                  onFeedback={(msgId, fb) =>
                    updateMessageFeedback(activeConversation.id, msgId, fb)
                  }
                  onRegenerate={handleRegenerate}
                  onRetry={handleRetry}
                  isGenerating={isGenerating}
                />
              ))
            )}

            {generatingConvId === activeConversation.id && (
              <div className="flex items-start gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[#252A30] bg-[#080A0C] p-1.5">
                  <RaihaMiniMark className="w-full h-auto" />
                </div>
                <div className="inline-flex items-center gap-2 rounded-xl border border-[#252A30] bg-[#12161A] px-4 py-3 text-xs text-[#B7BDC4]">
                  <Sparkles className="h-3.5 w-3.5 animate-pulse text-[#FFFFFF]" />
                  <span>RAIHA is retrieving grounded insights...</span>
                </div>
              </div>
            )}

            <div ref={messagesEndRef} />
          </div>

          {/* Bottom Composer + Quick Actions */}
          <div className="border-t border-[#1D2227] bg-[#0B0D10] p-4 sm:px-6">
            {attachments.length > 0 && (
              <div className="mb-2.5 flex flex-wrap gap-2">
                {attachments.map((att, idx) => (
                  <span
                    key={`${att.name}-${idx}`}
                    className="inline-flex items-center gap-2 rounded-lg border border-[#252A30] bg-[#15191D] px-2.5 py-1 text-xs text-[#F5F5F5]"
                  >
                    <FileText className="h-3.5 w-3.5 text-[#858D96]" />
                    <span>{att.name}</span>
                    <span className="text-[10px] text-[#858D96]">
                      {att.size}
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        setAttachments((prev) => prev.filter((_, i) => i !== idx))
                      }
                      aria-label={`Remove ${att.name}`}
                      className="text-[#858D96] hover:text-[#FFFFFF] cursor-pointer"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}

            {/* Message Input Bar */}
            <div className="flex items-end gap-2 rounded-xl border border-[#252A30] bg-[#15191D] px-3.5 py-2.5 focus-within:border-[#D8DDE2]">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => handleFileAttach(e.target.files)}
              />

              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                title="Attach file"
                aria-label="Attach file"
                className="mb-0.5 rounded-lg p-1.5 text-[#858D96] transition-colors hover:bg-[#1D2227] hover:text-[#F5F5F5] cursor-pointer"
              >
                <Paperclip className="h-4 w-4" />
              </button>

              <textarea
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                  }
                }}
                placeholder="Ask RAIHA anything..."
                className="max-h-32 min-h-[28px] flex-1 resize-none bg-transparent py-1 text-[13.5px] text-[#F5F5F5] placeholder-[#858D96] focus:outline-none"
              />

              <button
                type="button"
                disabled={!input.trim() || isGenerating}
                onClick={() => sendMessage()}
                aria-label="Send message"
                className="mb-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#FFFFFF] text-[#080A0C] transition-colors hover:bg-[#E5E8EB] disabled:bg-[#252A30] disabled:text-[#858D96] cursor-pointer disabled:cursor-not-allowed"
              >
                <Send className="h-4 w-4" />
              </button>
            </div>

            {/* Quick Action Chips */}
            <div
              ref={pickerRef}
              className="relative mt-3 flex flex-wrap items-center gap-2"
            >
              {QUICK_CHAT_ACTIONS.map((action) => (
                <button
                  key={action.label}
                  type="button"
                  disabled={isGenerating}
                  onClick={() => sendMessage(action.prompt)}
                  className="rounded-lg border border-[#252A30] bg-[#101316] px-3 py-1.5 text-xs font-medium text-[#D8DDE2] transition-colors hover:border-[#D8DDE2]/60 hover:bg-[#15191D] hover:text-[#FFFFFF] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  {action.label}
                </button>
              ))}

              <button
                type="button"
                onClick={() => setContextPickerOpen((prev) => !prev)}
                title="Attach workspace document context"
                aria-label="Attach workspace document context"
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-[#252A30] bg-[#101316] text-[#D8DDE2] transition-colors hover:border-[#D8DDE2]/60 hover:bg-[#15191D] cursor-pointer"
              >
                <Plus className="h-4 w-4" />
              </button>

              {contextPickerOpen && (
                <div className="absolute bottom-10 right-0 z-30 w-64 rounded-xl border border-[#252A30] bg-[#101316] p-2 shadow-2xl">
                  <p className="px-2 py-1 text-[11px] font-medium text-[#858D96]">
                    Attach Document Context
                  </p>
                  <div className="mt-1 max-h-48 space-y-0.5 overflow-y-auto">
                    {documents.map((doc) => (
                      <button
                        key={doc.id}
                        type="button"
                        onClick={() => {
                          setAttachments((prev) => [
                            ...prev,
                            {
                              id: doc.id,
                              projectId: doc.projectId,
                              name: doc.name,
                              type: doc.type,
                              size: doc.sizeLabel,
                            },
                          ]);
                          setContextPickerOpen(false);
                        }}
                        className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs text-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
                      >
                        <span className="truncate">{doc.name}</span>
                        <span className="ml-2 shrink-0 text-[10px] text-[#858D96]">
                          {doc.type}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </Card>
    </div>
  );
}
