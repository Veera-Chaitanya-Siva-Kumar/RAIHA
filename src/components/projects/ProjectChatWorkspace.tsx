"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUpRight,
  FolderLock,
  Globe,
  History,
  Plus,
  Send,
  Square,
} from "lucide-react";
import { RaihaMiniMark } from "@/components/brand/RaihaWordmark";
import { MessageBubble } from "@/components/chat/MessageBubble";
import {
  RecentChatsSidebar,
  type SidebarConversationSummary,
} from "@/components/chat/RecentChatsSidebar";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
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
import type { ChatMessage, ProjectItem } from "@/types";

interface ProjectChatWorkspaceProps {
  project: ProjectItem;
  indexedDocCount: number;
  totalDocCount: number;
  onInspectDocument: (documentId: string) => void;
  onLaunchFullAiChat: (draftPrompt?: string) => void;
}

function syncProjectChatUrlParam(convId: string | null) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (convId) {
    url.searchParams.set("conversation", convId);
  } else {
    url.searchParams.delete("conversation");
  }
  window.history.replaceState({}, "", `${url.pathname}${url.search}`);
}

export function ProjectChatWorkspace({
  project,
  indexedDocCount,
  totalDocCount,
  onInspectDocument,
  onLaunchFullAiChat,
}: ProjectChatWorkspaceProps) {
  const { userPreferences, addToast } = useApp();
  const { user, isAuthenticated, isInitializing } = useAuth();

  const [historyOpen, setHistoryOpen] = useState(true);
  const [conversations, setConversations] = useState<ApiChatConversation[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingConversations, setLoadingConversations] = useState(true);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");

  const [input, setInput] = useState("");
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

  const messagesEndRef = useRef<HTMLDivElement>(null);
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
        iconKey: "chat",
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

  const loadConversationDetail = useCallback(
    async (conversationId: string) => {
      setLoadingMessages(true);
      try {
        const detail = await fetchChatConversationDetail(conversationId, 200);
        if (!mountedRef.current) return;
        if (detail.conversation.project_id !== project.id) {
          setActiveConvId(null);
          setMessages([]);
          syncProjectChatUrlParam(null);
          return;
        }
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
          syncProjectChatUrlParam(null);
        }
      } finally {
        if (mountedRef.current) {
          setLoadingMessages(false);
        }
      }
    },
    [project.id]
  );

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

  useEffect(() => {
    if (!isAuthenticated || isInitializing) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const listRes = await fetchChatConversations({
            scope: "project",
            project_id: project.id,
            search: searchQuery.trim() || undefined,
            limit: 100,
          });
          if (cancelled || !mountedRef.current) return;

          setConversations(listRes.items);

          if (!activeConvIdRef.current) {
            const urlId =
              typeof window !== "undefined"
                ? new URLSearchParams(window.location.search).get("conversation")
                : null;
            const targetId =
              (urlId && listRes.items.some((c) => c.id === urlId) ? urlId : null) ??
              listRes.items[0]?.id ??
              null;
            if (targetId) {
              setActiveConvId(targetId);
              syncProjectChatUrlParam(targetId);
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
    project.id,
    searchQuery,
  ]);

  const executeStreamingTurn = useCallback(
    async (params: {
      conversationId: string;
      content: string;
      appendUserOptimistic?: boolean;
      replaceAssistantId?: string;
      retryToastLabel?: string;
    }) => {
      if (inFlightRef.current) return;
      inFlightRef.current = true;

      const controller = new AbortController();
      abortControllerRef.current = controller;
      setIsStreaming(true);

      const tempUserId = nextTempId("proj-u");
      const tempAssistantId = params.replaceAssistantId ?? nextTempId("proj-a");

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
            project_id: project.id,
            timezone,
            provider: parsedOverride?.provider ?? null,
            model: parsedOverride?.provider_model_id ?? null,
            use_external_web_search: webSearchEnabled,
          },
          {
            onStart: (data) => {
              if (!mountedRef.current) return;
              const realUser = mapApiChatMessageToChatMessage(data.user_message);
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
                errData.error_message || "Project AI response failed.";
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
                            projectId: project.id,
                          },
                        }
                      : m
                  )
                );
              }
              addToast({
                title: "Project AI response error",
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
          err instanceof Error ? err.message : "Failed to contact Project AI service.";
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
                    projectId: project.id,
                  },
                }
              : m
          )
        );
        addToast({
          title: "Project AI request failed",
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
      project.id,
      selectedModelOverride,
      timezone,
      webSearchEnabled,
    ]
  );

  const sendMessage = useCallback(
    async (textOverride?: string) => {
      const content = (textOverride ?? input).trim();
      if (!content || isStreaming || inFlightRef.current) return;

      if (!textOverride) setInput("");

      let targetConvId = activeConvId;
      if (!targetConvId) {
        try {
          const created = await createChatConversationApi({
            scope: "project",
            project_id: project.id,
            timezone,
          });
          if (!mountedRef.current) return;
          targetConvId = created.id;
          setConversations((prev) => [created, ...prev]);
          setActiveConvId(created.id);
          setMessages([]);
          syncProjectChatUrlParam(created.id);
        } catch (err) {
          addToast({
            title: "Failed to create project conversation",
            description: err instanceof Error ? err.message : undefined,
            variant: "error",
          });
          return;
        }
      }

      await executeStreamingTurn({
        conversationId: targetConvId,
        content,
        appendUserOptimistic: true,
      });
    },
    [
      activeConvId,
      addToast,
      executeStreamingTurn,
      input,
      isStreaming,
      project.id,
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
      syncProjectChatUrlParam(id);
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
    syncProjectChatUrlParam(null);
  }, [isStreaming]);

  const handleRenameConversation = useCallback(
    async (id: string, title: string) => {
      try {
        const updated = await updateChatConversationApi(id, { title });
        if (!mountedRef.current) return;
        setConversations((prev) => prev.map((c) => (c.id === id ? updated : c)));
        addToast({ title: "Project chat renamed", variant: "success" });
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
          syncProjectChatUrlParam(next);
          if (next) {
            void loadConversationDetail(next);
          } else {
            setMessages([]);
          }
        }
        addToast({ title: "Project chat deleted", variant: "default" });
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

      void executeStreamingTurn({
        conversationId: activeConvId,
        content: precedingUser.content,
        replaceAssistantId: messageId,
        retryToastLabel: "Response regenerated",
      });
    },
    [activeConvId, executeStreamingTurn, isStreaming, messages]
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
        replaceAssistantId: failedMessage.id,
      });
    },
    [activeConvId, executeStreamingTurn, isStreaming, messages]
  );

  const handleFeedback = useCallback((msgId: string, fb: "up" | "down" | null) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === msgId ? { ...m, feedback: fb } : m))
    );
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, isStreaming]);

  const quickProjectPrompts = [
    `Summarize the key findings and risks across ${project.name}'s documents`,
    "Compare open action items and technical requirements",
    "What is today's date and what should we review first?",
  ];

  return (
    <Card className="flex min-h-[560px] lg:h-[calc(100vh-260px)] flex-col overflow-hidden bg-[var(--bg-chat-panel)] lg:flex-row">
      {historyOpen && (
        <RecentChatsSidebar
          headerTitle="Project Chats"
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

      <div className="flex min-w-0 flex-1 flex-col bg-[var(--bg-chat-body)]">
        {/* Compact Workspace Chat Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)]/70 px-4 py-2.5 sm:px-5">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-primary)]">
              <FolderLock className="h-3 w-3 text-[#10B981]" />
              <span>{project.name}</span>
            </span>
            <span className="text-[11.5px] text-[var(--text-muted)]">
              {indexedDocCount} indexed of {totalDocCount} doc{totalDocCount === 1 ? "" : "s"}
            </span>
            {activeConversation && (
              <span className="truncate text-[11.5px] font-medium text-[var(--text-secondary)]">
                · {activeConversation.title}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Select AI model for project chat"
              data-testid="project-model-select"
              value={selectedModelOverride}
              onChange={(e) => setSelectedModelOverride(e.target.value)}
              className="max-w-[210px] truncate rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] text-[var(--text-primary)] focus:border-[var(--border-active)] focus:outline-none"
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
              aria-label="Select timezone for project chat"
              value={timezone}
              onChange={(e) => setTimezone(e.target.value)}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] text-[var(--text-body)] focus:border-[var(--border-active)] focus:outline-none"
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
              data-testid="project-web-search-toggle"
              className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] transition-colors cursor-pointer ${
                webSearchEnabled
                  ? "border-[var(--border-active)]/70 bg-[var(--bg-surface)] text-[var(--text-primary)]"
                  : "border-[var(--border-default)] bg-[var(--bg-main)] text-[var(--text-muted)]"
              }`}
            >
              <Globe className="h-3 w-3" />
              <span>Web {webSearchEnabled ? "On" : "Off"}</span>
            </button>

            <Button
              variant="secondary"
              size="sm"
              data-testid="project-new-chat-btn"
              onClick={handleNewChat}
            >
              <Plus className="h-3.5 w-3.5" />
              New Chat
            </Button>

            <Button
              variant="secondary"
              size="sm"
              onClick={() => setHistoryOpen((prev) => !prev)}
            >
              <History className="h-3.5 w-3.5" />
              History
            </Button>

            <Button
              variant="secondary"
              size="sm"
              onClick={() => onLaunchFullAiChat(input)}
            >
              <ArrowUpRight className="h-3.5 w-3.5" />
              Full AI Chat
            </Button>
          </div>
        </div>

        {/* Scrollable Messages */}
        <div
          data-testid="project-chat-messages"
          className="flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-6"
        >
          {loadingMessages || (loadingConversations && conversations.length === 0) ? (
            <div className="flex h-full min-h-[240px] items-center justify-center text-xs text-[var(--text-muted)]">
              Loading project conversations...
            </div>
          ) : messages.length === 0 ? (
            <div className="flex h-full min-h-[260px] flex-col items-center justify-center text-center px-4">
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full border border-[var(--border-default)] bg-[var(--bg-card)] p-2">
                <RaihaMiniMark className="w-full h-auto" />
              </div>
              <h3 className="text-base font-semibold text-[var(--text-primary)]">
                Conversational AI for {project.name}
              </h3>
              <p className="mt-1 max-w-lg text-xs leading-relaxed text-[var(--text-muted)]">
                Ask multi-turn questions scoped strictly to {project.name}&apos;s{" "}
                {indexedDocCount} indexed document{indexedDocCount === 1 ? "" : "s"},
                project context, live time, and optional external web search.
              </p>

              <div className="mt-4 flex flex-wrap justify-center gap-2 max-w-2xl">
                {quickProjectPrompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled={isStreaming}
                    onClick={() => void sendMessage(prompt)}
                    className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-card)] px-3 py-1.5 text-xs text-[var(--text-secondary)] transition-colors hover:border-[var(--border-active)]/60 hover:bg-[var(--bg-surface)] hover:text-[var(--text-strong)] cursor-pointer"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg) => (
              <MessageBubble
                key={msg.id}
                message={msg}
                userInitials={userInitials}
                onInspectCitation={onInspectDocument}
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

        {/* Fixed Bottom Composer */}
        <div className="border-t border-[var(--border-divider)] bg-[var(--bg-recessed)] p-4 sm:px-6">
          <div className="flex items-end gap-2 rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2.5 focus-within:border-[var(--border-active)]">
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
              placeholder={`Ask about ${project.name}'s documents, follow-up questions, or web research...`}
              data-testid="project-chat-input"
              className="max-h-32 min-h-[28px] flex-1 resize-none bg-transparent py-1 text-[13.5px] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none"
            />

            {isStreaming ? (
              <button
                type="button"
                onClick={() => abortControllerRef.current?.abort()}
                aria-label="Stop generation"
                data-testid="project-stop-btn"
                className="mb-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-card)] text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
              >
                <Square className="h-3.5 w-3.5" />
              </button>
            ) : (
              <button
                type="button"
                disabled={!input.trim()}
                onClick={() => void sendMessage()}
                aria-label="Send project message"
                data-testid="project-send-btn"
                className="mb-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--btn-primary-bg)] text-[var(--btn-primary-text)] transition-colors hover:bg-[var(--btn-primary-hover)] disabled:bg-[var(--border-default)] disabled:text-[var(--text-muted)] cursor-pointer disabled:cursor-not-allowed"
              >
                <Send className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
      </div>
    </Card>
  );
}
