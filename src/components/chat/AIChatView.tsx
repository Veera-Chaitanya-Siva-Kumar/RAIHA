"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  FileText,
  Globe,
  History,
  Paperclip,
  Plus,
  Send,
  Square,
  X,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { RaihaMiniMark } from "@/components/brand/RaihaWordmark";
import { MessageBubble } from "@/components/chat/MessageBubble";
import {
  RecentChatsSidebar,
  type SidebarConversationSummary,
} from "@/components/chat/RecentChatsSidebar";
import { StatusPill } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { QUICK_CHAT_ACTIONS } from "@/data/chat";
import { fetchAiModels } from "@/lib/api/agents";
import { ApiError } from "@/lib/api/client";
import {
  createChatConversationApi,
  deleteChatConversationApi,
  fetchChatConversationDetail,
  fetchChatConversations,
  streamChatMessageApi,
  updateChatConversationApi,
} from "@/lib/api/chats";
import type {
  ApiAiModelSummary,
  ApiChatConversation,
} from "@/lib/api/types";
import {
  CHAT_TIMEZONE_OPTIONS,
  DEFAULT_CHAT_TIMEZONE,
  formatChatTimestamp,
  mapApiChatMessageToChatMessage,
} from "@/lib/chat/chatMappers";
import type {
  ChatAttachment,
  ChatConversationScope,
  ChatMessage,
} from "@/types";
import { formatFileSize } from "@/utils/format";

function syncConversationQueryParam(convId: string | null) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (convId) {
    url.searchParams.set("conversation", convId);
  } else {
    url.searchParams.delete("conversation");
  }
  window.history.replaceState({}, "", `${url.pathname}${url.search}`);
}

export function AIChatView() {
  const { user } = useAuth();
  return <AIChatWorkspace key={user?.id ?? "anon"} />;
}

function AIChatWorkspace() {
  const {
    pendingChatDispatch,
    acknowledgePendingChatDispatch,
    documents,
    userPreferences,
    addToast,
  } = useApp();
  const { user, isAuthenticated, isInitializing } = useAuth();

  const [historyOpen, setHistoryOpen] = useState(true);
  const [conversations, setConversations] = useState<ApiChatConversation[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingConversations, setLoadingConversations] = useState(true);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");

  const [input, setInput] = useState("");
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [contextPickerOpen, setContextPickerOpen] = useState(false);
  const [availableModels, setAvailableModels] = useState<ApiAiModelSummary[]>([]);
  const [selectedModelOverride, setSelectedModelOverride] = useState<string>("");
  const [timezone, setTimezone] = useState<string>(() => {
    try {
      const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (detected && CHAT_TIMEZONE_OPTIONS.includes(detected)) return detected;
    } catch {
      // fallback
    }
    return DEFAULT_CHAT_TIMEZONE;
  });
  const [webSearchEnabled, setWebSearchEnabled] = useState(true);

  const [isStreaming, setIsStreaming] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const inFlightRef = useRef(false);
  const tempSeqRef = useRef(0);
  const activeConvIdRef = useRef<string | null>(null);

  useEffect(() => {
    activeConvIdRef.current = activeConvId;
  }, [activeConvId]);

  const userInitials = useMemo(() => {
    const name = user?.full_name?.trim();
    if (!name) return "VC";
    const parts = name.split(/\s+/).filter(Boolean);
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
  }, [user?.full_name]);

  const activeConversation = useMemo(
    () => conversations.find((c) => c.id === activeConvId) ?? null,
    [conversations, activeConvId]
  );

  const settingsDefaultLabel = useMemo(() => {
    if (userPreferences?.preferred_ai_provider && userPreferences?.preferred_ai_model) {
      return `Settings Default (${userPreferences.preferred_ai_provider} · ${userPreferences.preferred_ai_model})`;
    }
    if (userPreferences?.preferred_ai_model) {
      return `Settings Default (${userPreferences.preferred_ai_model})`;
    }
    return "Settings Default";
  }, [userPreferences]);

  const sidebarItems: SidebarConversationSummary[] = useMemo(
    () =>
      conversations.map((conv) => ({
        id: conv.id,
        title: conv.title,
        lastActivity: formatChatTimestamp(conv.last_message_at ?? conv.updated_at),
        iconKey: conv.document_id ? "document" : "chat",
        messageCount: conv.message_count,
      })),
    [conversations]
  );

  const nextTempId = useCallback((prefix: string) => {
    tempSeqRef.current += 1;
    return `${prefix}-${tempSeqRef.current}`;
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      inFlightRef.current = false;
      abortControllerRef.current?.abort();
    };
  }, []);

  const loadConversationDetail = useCallback(async (conversationId: string) => {
    setLoadingMessages(true);
    try {
      const detail = await fetchChatConversationDetail(conversationId, 200);
      if (!mountedRef.current) return;
      setConversations((prev) => {
        const exists = prev.some((c) => c.id === detail.conversation.id);
        return exists
          ? prev.map((c) => (c.id === detail.conversation.id ? detail.conversation : c))
          : [detail.conversation, ...prev];
      });
      setMessages(detail.messages.map((m) => mapApiChatMessageToChatMessage(m)));
    } catch (err) {
      if (!mountedRef.current) return;
      if (err instanceof ApiError && (err.status === 404 || err.status === 403)) {
        setActiveConvId(null);
        setMessages([]);
        syncConversationQueryParam(null);
      }
    } finally {
      if (mountedRef.current) {
        setLoadingMessages(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!isAuthenticated || isInitializing) return;
    let cancelled = false;
    void fetchAiModels()
      .then((res) => {
        if (!cancelled && mountedRef.current) {
          setAvailableModels(res.items.filter((m) => m.configured));
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, isInitializing]);

  // Load general conversations on mount / search change
  useEffect(() => {
    if (!isAuthenticated || isInitializing) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const listRes = await fetchChatConversations({
            scope: "general",
            search: searchQuery.trim() || undefined,
            limit: 100,
          });
          if (cancelled || !mountedRef.current) return;

          setConversations(listRes.items);

          if (!activeConvIdRef.current && !pendingChatDispatch) {
            const urlId =
              typeof window !== "undefined"
                ? new URLSearchParams(window.location.search).get("conversation")
                : null;
            const targetId = urlId || listRes.items[0]?.id || null;
            if (targetId) {
              setActiveConvId(targetId);
              syncConversationQueryParam(targetId);
              await loadConversationDetail(targetId);
            }
          }
        } catch {
          // non-blocking initial fetch
        } finally {
          if (!cancelled && mountedRef.current) {
            setLoadingConversations(false);
          }
        }
      })();
    }, searchQuery ? 200 : 0);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [
    isAuthenticated,
    isInitializing,
    loadConversationDetail,
    pendingChatDispatch,
    searchQuery,
  ]);

  const executeStreamingTurn = useCallback(
    async (params: {
      conversationId: string;
      content: string;
      scope: ChatConversationScope;
      attachments?: ChatAttachment[];
      appendUserOptimistic?: boolean;
      replaceAssistantId?: string;
      retryToastLabel?: string;
    }) => {
      if (inFlightRef.current) return;
      inFlightRef.current = true;

      const controller = new AbortController();
      abortControllerRef.current = controller;
      setIsStreaming(true);

      const tempUserId = nextTempId("temp-u");
      const tempAssistantId = params.replaceAssistantId ?? nextTempId("temp-a");

      const parsedOverride = selectedModelOverride
        ? availableModels.find(
            (m) => `${m.provider}:${m.provider_model_id}` === selectedModelOverride
          )
        : null;

      if (params.appendUserOptimistic) {
        const userOptimistic: ChatMessage = {
          id: tempUserId,
          role: "user",
          content: params.content,
          timestamp: "Just now",
          attachments:
            params.attachments && params.attachments.length > 0
              ? params.attachments
              : undefined,
        };
        const assistantPlaceholder: ChatMessage = {
          id: tempAssistantId,
          role: "assistant",
          content: "",
          timestamp: "Just now",
          toolTrace: [],
          isStreaming: true,
        };
        setMessages((prev) => [...prev, userOptimistic, assistantPlaceholder]);
      } else if (params.replaceAssistantId) {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === params.replaceAssistantId
              ? {
                  ...m,
                  content: "",
                  error: undefined,
                  toolTrace: [],
                  toolsUsed: [],
                  citations: [],
                  webSources: [],
                  grounding: undefined,
                  isStreaming: true,
                }
              : m
          )
        );
      }

      let activeAssistantMsgId = tempAssistantId;
      let receivedTerminalEvent = false;

      try {
        await streamChatMessageApi(
          params.conversationId,
          {
            content: params.content,
            project_id: params.scope.projectId ?? null,
            document_id: params.scope.documentId ?? null,
            timezone,
            provider: parsedOverride?.provider ?? null,
            model: parsedOverride?.provider_model_id ?? null,
            use_external_web_search: webSearchEnabled,
          },
          {
            onStart: (data) => {
              if (!mountedRef.current) return;
              const realUser = mapApiChatMessageToChatMessage(data.user_message);
              realUser.attachments = params.attachments;
              setMessages((prev) =>
                prev.map((m) => (m.id === tempUserId ? realUser : m))
              );
            },
            onToolStart: (trace) => {
              if (!mountedRef.current) return;
              setMessages((prev) =>
                prev.map((m) => {
                  if (m.id !== activeAssistantMsgId) return m;
                  const existing = m.toolTrace ?? [];
                  const idx = existing.findIndex(
                    (t) => t.tool === trace.tool && t.status === "running"
                  );
                  const updated =
                    idx >= 0
                      ? existing.map((t, i) => (i === idx ? trace : t))
                      : [...existing, trace];
                  return { ...m, toolTrace: updated };
                })
              );
            },
            onToolResult: (trace) => {
              if (!mountedRef.current) return;
              setMessages((prev) =>
                prev.map((m) => {
                  if (m.id !== activeAssistantMsgId) return m;
                  const existing = m.toolTrace ?? [];
                  const idx = existing.findIndex(
                    (t) => t.tool === trace.tool && t.status === "running"
                  );
                  const updated =
                    idx >= 0
                      ? existing.map((t, i) => (i === idx ? trace : t))
                      : [...existing, trace];
                  return { ...m, toolTrace: updated };
                })
              );
            },
            onDelta: (delta) => {
              if (!mountedRef.current) return;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === activeAssistantMsgId
                    ? { ...m, content: `${m.content}${delta}`, isStreaming: true }
                    : m
                )
              );
            },
            onComplete: (turn) => {
              receivedTerminalEvent = true;
              if (!mountedRef.current) return;
              const finalAssistant = mapApiChatMessageToChatMessage(
                turn.assistant_message,
                params.content
              );
              const finalUser = mapApiChatMessageToChatMessage(turn.user_message);
              finalUser.attachments = params.attachments;
              const previousId = activeAssistantMsgId;
              activeAssistantMsgId = finalAssistant.id;

              setMessages((prev) =>
                prev.map((m) => {
                  if (m.id === tempUserId || m.id === finalUser.id) return finalUser;
                  if (m.id === previousId) return finalAssistant;
                  return m;
                })
              );
              setConversations((prev) => {
                const rest = prev.filter((c) => c.id !== turn.conversation.id);
                return [turn.conversation, ...rest];
              });

              if (params.retryToastLabel) {
                addToast({ title: params.retryToastLabel, variant: "default" });
              }
            },
            onErrorEvent: (errData) => {
              receivedTerminalEvent = true;
              if (!mountedRef.current) return;
              const errMsgText =
                errData.error_message || "AI generation failed. Please try again.";
              if (errData.turn) {
                const finalAssistant = mapApiChatMessageToChatMessage(
                  errData.turn.assistant_message,
                  params.content
                );
                const previousId = activeAssistantMsgId;
                setMessages((prev) =>
                  prev.map((m) => (m.id === previousId ? finalAssistant : m))
                );
                setConversations((prev) => {
                  const rest = prev.filter((c) => c.id !== errData.turn!.conversation.id);
                  return [errData.turn!.conversation, ...rest];
                });
              } else {
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === activeAssistantMsgId
                      ? {
                          ...m,
                          isStreaming: false,
                          content: errMsgText,
                          error: {
                            message: errMsgText,
                            retryQuestion: params.content,
                            documentId: params.scope.documentId ?? null,
                            projectId: params.scope.projectId ?? null,
                          },
                        }
                      : m
                  )
                );
              }
              addToast({
                title: "Assistant response error",
                description: errMsgText,
                variant: "error",
              });
            },
          },
          controller.signal
        );

        if (!receivedTerminalEvent && mountedRef.current && !controller.signal.aborted) {
          await loadConversationDetail(params.conversationId);
        }
      } catch (err) {
        if (!mountedRef.current) return;
        if (err instanceof Error && err.name === "AbortError") {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === activeAssistantMsgId ? { ...m, isStreaming: false } : m
            )
          );
          return;
        }
        const messageText =
          err instanceof Error ? err.message : "Failed to reach assistant service.";
        const status = err instanceof ApiError ? err.status : undefined;
        setMessages((prev) =>
          prev.map((m) =>
            m.id === activeAssistantMsgId
              ? {
                  ...m,
                  isStreaming: false,
                  content: messageText,
                  error: {
                    message: messageText,
                    status,
                    retryQuestion: params.content,
                    documentId: params.scope.documentId ?? null,
                    projectId: params.scope.projectId ?? null,
                  },
                }
              : m
          )
        );
        addToast({
          title: "Chat request failed",
          description: messageText,
          variant: "error",
        });
      } finally {
        inFlightRef.current = false;
        abortControllerRef.current = null;
        if (mountedRef.current) {
          setIsStreaming(false);
        }
      }
    },
    [
      addToast,
      availableModels,
      loadConversationDetail,
      nextTempId,
      selectedModelOverride,
      timezone,
      webSearchEnabled,
    ]
  );

  // Consume cross-page "Ask RAIHA" / Hero / Search dispatches
  useEffect(() => {
    if (
      !pendingChatDispatch ||
      !isAuthenticated ||
      isInitializing ||
      isStreaming ||
      inFlightRef.current
    ) {
      return;
    }

    const dispatch = pendingChatDispatch;
    let cancelled = false;

    const frameId = window.requestAnimationFrame(() => {
      if (cancelled || !mountedRef.current || inFlightRef.current) return;
      acknowledgePendingChatDispatch(dispatch.dispatchId);

      void (async () => {
        try {
          const created = await createChatConversationApi({
            scope: "general",
            project_id: dispatch.scope.projectId ?? null,
            document_id: dispatch.scope.documentId ?? null,
            timezone,
          });
          if (!mountedRef.current) return;
          setConversations((prev) => [created, ...prev]);
          setActiveConvId(created.id);
          setMessages([]);
          syncConversationQueryParam(created.id);

          await executeStreamingTurn({
            conversationId: created.id,
            content: dispatch.question,
            scope: dispatch.scope,
            appendUserOptimistic: true,
          });
        } catch (err) {
          if (!mountedRef.current) return;
          addToast({
            title: "Unable to start chat",
            description:
              err instanceof Error ? err.message : "Could not initialize conversation.",
            variant: "error",
          });
        }
      })();
    });

    return () => {
      cancelled = true;
      window.cancelAnimationFrame(frameId);
    };
  }, [
    acknowledgePendingChatDispatch,
    addToast,
    executeStreamingTurn,
    isAuthenticated,
    isInitializing,
    isStreaming,
    pendingChatDispatch,
    timezone,
  ]);

  const sendMessage = useCallback(
    async (textOverride?: string) => {
      const content = (textOverride ?? input).trim();
      if (!content || isStreaming || inFlightRef.current) return;

      const currentAttachments = [...attachments];
      const attachedDoc = currentAttachments.find((a) => a.id);
      const scope: ChatConversationScope = {
        documentId:
          attachedDoc?.id ?? activeConversation?.document_id ?? null,
        projectId:
          attachedDoc?.projectId ?? activeConversation?.project_id ?? null,
      };

      if (!textOverride) setInput("");
      setAttachments([]);

      let targetConvId = activeConvId;
      if (!targetConvId) {
        try {
          const created = await createChatConversationApi({
            scope: "general",
            project_id: scope.projectId ?? null,
            document_id: scope.documentId ?? null,
            timezone,
          });
          if (!mountedRef.current) return;
          targetConvId = created.id;
          setConversations((prev) => [created, ...prev]);
          setActiveConvId(created.id);
          setMessages([]);
          syncConversationQueryParam(created.id);
        } catch (err) {
          addToast({
            title: "Failed to create conversation",
            description: err instanceof Error ? err.message : undefined,
            variant: "error",
          });
          return;
        }
      }

      await executeStreamingTurn({
        conversationId: targetConvId,
        content,
        scope,
        attachments: currentAttachments,
        appendUserOptimistic: true,
      });
    },
    [
      activeConvId,
      activeConversation?.document_id,
      activeConversation?.project_id,
      addToast,
      attachments,
      executeStreamingTurn,
      input,
      isStreaming,
      timezone,
    ]
  );

  const handleSelectConversation = useCallback(
    (id: string) => {
      if (id === activeConvId) return;
      if (isStreaming) {
        abortControllerRef.current?.abort();
      }
      setActiveConvId(id);
      syncConversationQueryParam(id);
      void loadConversationDetail(id);
    },
    [activeConvId, isStreaming, loadConversationDetail]
  );

  const handleNewChat = useCallback(() => {
    if (isStreaming) {
      abortControllerRef.current?.abort();
    }
    setActiveConvId(null);
    setMessages([]);
    setInput("");
    setAttachments([]);
    syncConversationQueryParam(null);
  }, [isStreaming]);

  const handleRenameConversation = useCallback(
    async (id: string, title: string) => {
      try {
        const updated = await updateChatConversationApi(id, { title });
        if (!mountedRef.current) return;
        setConversations((prev) => prev.map((c) => (c.id === id ? updated : c)));
        addToast({ title: "Conversation renamed", variant: "success" });
      } catch (err) {
        addToast({
          title: "Rename failed",
          description: err instanceof Error ? err.message : undefined,
          variant: "error",
        });
      }
    },
    [addToast]
  );

  const handleDeleteConversation = useCallback(
    async (id: string) => {
      try {
        await deleteChatConversationApi(id);
        if (!mountedRef.current) return;
        const remaining = conversations.filter((c) => c.id !== id);
        setConversations(remaining);
        if (activeConvId === id) {
          const next = remaining[0]?.id ?? null;
          setActiveConvId(next);
          syncConversationQueryParam(next);
          if (next) {
            void loadConversationDetail(next);
          } else {
            setMessages([]);
          }
        }
        addToast({ title: "Conversation deleted", variant: "default" });
      } catch (err) {
        addToast({
          title: "Delete failed",
          description: err instanceof Error ? err.message : undefined,
          variant: "error",
        });
      }
    },
    [activeConvId, addToast, conversations, loadConversationDetail]
  );

  const handleRegenerate = useCallback(
    (messageId: string) => {
      if (isStreaming || inFlightRef.current || !activeConvId) return;
      const idx = messages.findIndex((m) => m.id === messageId);
      const precedingUser = [...messages.slice(0, idx)]
        .reverse()
        .find((m) => m.role === "user");
      if (!precedingUser) return;

      const attachedDoc = precedingUser.attachments?.find((a) => a.id);
      void executeStreamingTurn({
        conversationId: activeConvId,
        content: precedingUser.content,
        scope: {
          documentId: attachedDoc?.id ?? activeConversation?.document_id ?? null,
          projectId: attachedDoc?.projectId ?? activeConversation?.project_id ?? null,
        },
        replaceAssistantId: messageId,
        retryToastLabel: "Response regenerated",
      });
    },
    [
      activeConvId,
      activeConversation?.document_id,
      activeConversation?.project_id,
      executeStreamingTurn,
      isStreaming,
      messages,
    ]
  );

  const handleRetry = useCallback(
    (failedMessage: ChatMessage) => {
      if (isStreaming || inFlightRef.current || !activeConvId) return;
      const idx = messages.findIndex((m) => m.id === failedMessage.id);
      const precedingUser =
        idx >= 0
          ? [...messages.slice(0, idx)].reverse().find((m) => m.role === "user")
          : undefined;
      const question = failedMessage.error?.retryQuestion || precedingUser?.content;
      if (!question) return;

      void executeStreamingTurn({
        conversationId: activeConvId,
        content: question,
        scope: {
          documentId:
            failedMessage.error?.documentId ?? activeConversation?.document_id ?? null,
          projectId:
            failedMessage.error?.projectId ?? activeConversation?.project_id ?? null,
        },
        replaceAssistantId: failedMessage.id,
      });
    },
    [
      activeConvId,
      activeConversation?.document_id,
      activeConversation?.project_id,
      executeStreamingTurn,
      isStreaming,
      messages,
    ]
  );

  const handleFeedback = useCallback((msgId: string, fb: "up" | "down" | null) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === msgId ? { ...m, feedback: fb } : m))
    );
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, isStreaming]);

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

  return (
    <div className="flex flex-col gap-4">
      {/* Compact Cosmic Page Header — keeps maximum vertical space for chat */}
      <Card variant="glass" className="relative overflow-hidden px-5 py-4">
        <CosmicBackdrop variant="spiral-galaxy" placement="corner" />
        <div className="relative z-10 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-tight text-[var(--text-strong)]">
                AI Assistant
              </h1>
              <StatusPill
                dot
                tone="info"
                label="Hybrid RAG · Tools · Live Stream"
              />
            </div>
            <p className="mt-1 text-[13px] text-[var(--text-muted)]">
              Ask general questions, query internal documents, or research live web sources with persistent multi-turn history.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <Button
              variant="primary"
              data-testid="general-new-chat-btn"
              onClick={handleNewChat}
            >
              <Plus className="h-4 w-4" />
              <span>New Chat</span>
            </Button>

            <Button
              variant="secondary"
              onClick={() => setHistoryOpen((prev) => !prev)}
            >
              <History className="h-4 w-4 text-[var(--text-body)]" />
              <span>History</span>
            </Button>
          </div>
        </div>
      </Card>

      {/* Main Split Chat Workspace */}
      <Card variant="glass" className="flex min-h-[580px] lg:h-[calc(100vh-215px)] flex-col overflow-hidden bg-[var(--bg-chat-panel)] lg:flex-row">
        {historyOpen && (
          <RecentChatsSidebar
            conversations={sidebarItems}
            activeId={activeConvId ?? ""}
            onSelect={handleSelectConversation}
            onClose={() => setHistoryOpen(false)}
            onNewChat={handleNewChat}
            searchQuery={searchQuery}
            onSearchChange={setSearchQuery}
            onRename={handleRenameConversation}
            onDelete={handleDeleteConversation}
          />
        )}

        {/* Right Conversation Workspace */}
        <div className="flex min-w-0 flex-1 flex-col bg-[var(--bg-chat-body)]">
          {/* Active Conversation Scope / Model Controls Bar */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)]/60 px-4 py-2 text-[11.5px] sm:px-6">
            <div className="flex flex-wrap items-center gap-2 min-w-0">
              <span className="truncate font-medium text-[var(--text-primary)]">
                {activeConversation ? activeConversation.title : "New Conversation"}
              </span>
              {activeConversation?.project_name && (
                <span className="rounded border border-[var(--border-default)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10.5px] text-[var(--text-body)]">
                  Project: {activeConversation.project_name}
                </span>
              )}
              {activeConversation?.document_name && (
                <span className="rounded border border-[var(--border-default)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10.5px] text-[var(--text-body)]">
                  Doc: {activeConversation.document_name}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Select AI model"
                data-testid="general-model-select"
                value={selectedModelOverride}
                onChange={(e) => setSelectedModelOverride(e.target.value)}
                className="max-w-[230px] truncate rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-2 py-1 text-[11px] text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
              >
                <option value="">{settingsDefaultLabel}</option>
                {availableModels.map((m) => (
                  <option
                    key={`${m.provider}:${m.provider_model_id}`}
                    value={`${m.provider}:${m.provider_model_id}`}
                  >
                    {m.provider} · {m.display_name || m.provider_model_id}
                  </option>
                ))}
              </select>

              <select
                aria-label="Select timezone"
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                className="rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-2 py-1 text-[11px] text-[var(--text-body)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
              >
                {CHAT_TIMEZONE_OPTIONS.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>

              <button
                type="button"
                onClick={() => setWebSearchEnabled((prev) => !prev)}
                aria-pressed={webSearchEnabled}
                title="Toggle external web search tool"
                data-testid="general-web-search-toggle"
                className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] transition-colors cursor-pointer ${
                  webSearchEnabled
                    ? "border-[var(--cosmic-rim-active)] bg-[var(--bg-surface)] text-[var(--text-strong)] shadow-[var(--cosmic-glow-soft)]"
                    : "border-[var(--cosmic-rim-border)] bg-[var(--bg-main)] text-[var(--text-muted)]"
                }`}
              >
                <Globe className="h-3 w-3" />
                <span>Web Search {webSearchEnabled ? "On" : "Off"}</span>
              </button>
            </div>
          </div>

          {/* Scrollable Messages */}
          <div
            data-testid="general-chat-messages"
            className="flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-6"
          >
            {loadingMessages || (loadingConversations && conversations.length === 0) ? (
              <div className="flex h-full min-h-[240px] items-center justify-center text-xs text-[var(--text-muted)]">
                Loading conversation history...
              </div>
            ) : messages.length === 0 ? (
              <div className="flex h-full min-h-[260px] flex-col items-center justify-center text-center px-4">
                <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-full border border-[var(--cosmic-rim-hover)] bg-[radial-gradient(circle_at_35%_30%,var(--orb-stop-1),var(--orb-stop-2)_48%,var(--orb-stop-3)_85%,var(--orb-stop-4))] p-2.5 shadow-[var(--cosmic-glow-soft)]">
                  <RaihaMiniMark className="w-full h-auto" />
                </div>
                <h3 className="text-base font-semibold text-[var(--text-strong)]">
                  Ready to assist with RAIHA
                </h3>
                <p className="mt-1 max-w-md text-xs leading-relaxed text-[var(--text-muted)]">
                  Ask general questions, request today&apos;s date or time, search live web sources, or attach a workspace document for grounded RAG analysis.
                </p>
              </div>
            ) : (
              messages.map((msg) => (
                <MessageBubble
                  key={msg.id}
                  message={msg}
                  userInitials={userInitials}
                  onCopy={() =>
                    addToast({
                      title: "Copied response to clipboard",
                      variant: "success",
                    })
                  }
                  onFeedback={handleFeedback}
                  onRegenerate={handleRegenerate}
                  onRetry={handleRetry}
                  isGenerating={isStreaming}
                />
              ))
            )}

            <div ref={messagesEndRef} />
          </div>

          {/* Bottom Composer + Quick Actions */}
          <div className="border-t border-[var(--border-divider)] bg-[var(--bg-recessed)] p-4 sm:px-6">
            {attachments.length > 0 && (
              <div className="mb-2.5 flex flex-wrap gap-2">
                {attachments.map((att, idx) => (
                  <span
                    key={`${att.name}-${idx}`}
                    className="inline-flex items-center gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-xs text-[var(--text-primary)]"
                  >
                    <FileText className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                    <span>{att.name}</span>
                    <span className="text-[10px] text-[var(--text-muted)]">
                      {att.size}
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        setAttachments((prev) => prev.filter((_, i) => i !== idx))
                      }
                      aria-label={`Remove ${att.name}`}
                      className="text-[var(--text-muted)] hover:text-[var(--text-strong)] cursor-pointer"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}

            {/* Message Input Bar */}
            <div className="flex items-end gap-2 rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3.5 py-2.5 focus-within:border-[var(--cosmic-rim-active)] focus-within:shadow-[var(--cosmic-glow-soft)] transition-all">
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
                className="mb-0.5 rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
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
                    void sendMessage();
                  }
                }}
                placeholder="Ask RAIHA anything..."
                data-testid="general-chat-input"
                className="max-h-32 min-h-[28px] flex-1 resize-none bg-transparent py-1 text-[13.5px] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none"
              />

              {isStreaming ? (
                <button
                  type="button"
                  onClick={() => abortControllerRef.current?.abort()}
                  aria-label="Stop generation"
                  data-testid="general-stop-btn"
                  className="mb-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-card)] text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                >
                  <Square className="h-3.5 w-3.5" />
                </button>
              ) : (
                <button
                  type="button"
                  disabled={!input.trim()}
                  onClick={() => void sendMessage()}
                  aria-label="Send message"
                  data-testid="general-send-btn"
                  className="mb-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--btn-primary-bg)] text-[var(--btn-primary-text)] transition-colors hover:bg-[var(--btn-primary-hover)] disabled:bg-[var(--border-default)] disabled:text-[var(--text-muted)] cursor-pointer disabled:cursor-not-allowed"
                >
                  <Send className="h-4 w-4" />
                </button>
              )}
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
                  disabled={isStreaming}
                  onClick={() => void sendMessage(action.prompt)}
                  className="cosmic-card-interactive rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-strong)] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  {action.label}
                </button>
              ))}

              <button
                type="button"
                onClick={() => setContextPickerOpen((prev) => !prev)}
                title="Attach workspace document context"
                aria-label="Attach workspace document context"
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-card)] text-[var(--text-secondary)] transition-colors hover:border-[var(--border-active)]/60 hover:bg-[var(--bg-surface)] cursor-pointer"
              >
                <Plus className="h-4 w-4" />
              </button>

              {contextPickerOpen && (
                <div className="absolute bottom-10 right-0 z-30 w-64 rounded-xl border border-[var(--border-default)] bg-[var(--bg-card)] p-2 shadow-2xl">
                  <p className="px-2 py-1 text-[11px] font-medium text-[var(--text-muted)]">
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
                        className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] cursor-pointer"
                      >
                        <span className="truncate">{doc.name}</span>
                        <span className="ml-2 shrink-0 text-[10px] text-[var(--text-muted)]">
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
