"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  Bot,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  FolderKanban,
  Globe,
  MessageSquare,
  PanelLeft,
  Pencil,
  Plus,
  SendHorizontal,
  Sparkles,
  Square,
  Terminal,
  Trash2,
} from "lucide-react";
import { ExecutionStatusBadge } from "@/components/agents/AgentExecutionModal";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  createAgentConversationApi,
  deleteAgentConversationApi,
  fetchAgentConversationDetail,
  fetchAgentConversations,
  streamAgentConversationMessageApi,
} from "@/lib/api/agents";
import type {
  ApiAgent,
  ApiAgentConversation,
  ApiAgentExecutionToolTrace,
  ApiAgentMessage,
  ApiAgentWebCitation,
} from "@/lib/api/types";
import type { DocumentItem, ProjectItem } from "@/types";
import { formatRelativeTime } from "@/utils/format";

const TIMEZONE_OPTIONS = [
  "Asia/Kolkata",
  "UTC",
  "America/New_York",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Asia/Singapore",
  "Australia/Sydney",
];

function isSafeHttpUrl(rawUrl: string): boolean {
  try {
    const u = new URL(rawUrl);
    return u.protocol === "https:" || u.protocol === "http:";
  } catch {
    return false;
  }
}

interface AgentConversationWorkspaceProps {
  agent: ApiAgent;
  initialConversationId?: string | null;
  projects: ProjectItem[];
  documents: DocumentItem[];
  onBack: () => void;
  onEditAgent: (agent: ApiAgent) => void;
  onConversationChange?: (conversationId: string | null) => void;
  onTurnCompleted?: () => void;
  onToast: (toast: { title: string; variant?: "default" | "success" | "error" }) => void;
}

function WorkspaceBody({
  agent,
  initialConversationId,
  projects,
  documents,
  onBack,
  onEditAgent,
  onConversationChange,
  onTurnCompleted,
  onToast,
}: AgentConversationWorkspaceProps) {
  const [conversations, setConversations] = useState<ApiAgentConversation[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(
    initialConversationId ?? null
  );
  const [messages, setMessages] = useState<ApiAgentMessage[]>([]);

  const [loadingConversations, setLoadingConversations] = useState(true);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [showInstructions, setShowInstructions] = useState(false);

  // Composer & Scope
  const [composerText, setComposerText] = useState("");
  const [projectId, setProjectId] = useState<string>("");
  const [documentId, setDocumentId] = useState<string>("");
  const [timezone, setTimezone] = useState<string>("Asia/Kolkata");

  // Streaming / Tool Live State
  const [isStreaming, setIsStreaming] = useState(false);
  const [streamingContent, setStreamingContent] = useState("");
  const [streamingTools, setStreamingTools] = useState<ApiAgentExecutionToolTrace[]>([]);
  const [streamError, setStreamError] = useState<string | null>(null);

  const abortControllerRef = useRef<AbortController | null>(null);
  const chatBottomRef = useRef<HTMLDivElement | null>(null);
  const tempMsgCounterRef = useRef(0);
  const skipNextLoadConvIdRef = useRef<string | null>(null);

  const scopedDocuments = useMemo(() => {
    const effectivePid = projectId || agent.project_id || "";
    if (!effectivePid) return documents;
    return documents.filter((d) => d.projectId === effectivePid);
  }, [documents, projectId, agent.project_id]);

  const activeConversation = useMemo(
    () => conversations.find((c) => c.id === activeConversationId) ?? null,
    [conversations, activeConversationId]
  );

  // Scroll smoothly as messages or streamed tokens update
  useEffect(() => {
    chatBottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, streamingContent, streamingTools.length]);

  // Load persisted conversations for this agent on mount
  useEffect(() => {
    let active = true;
    fetchAgentConversations(agent.id, { limit: 100 })
      .then((res) => {
        if (!active) return;
        setConversations(res.items);
        setActiveConversationId((prev) => {
          if (prev && res.items.some((c) => c.id === prev)) return prev;
          return res.items[0]?.id ?? null;
        });
      })
      .catch((err) => {
        if (!active) return;
        setStreamError(
          err instanceof Error ? err.message : "Failed to load agent conversations."
        );
      })
      .finally(() => {
        if (active) setLoadingConversations(false);
      });
    return () => {
      active = false;
    };
  }, [agent.id]);

  // Sync URL query param + load messages whenever activeConversationId changes
  useEffect(() => {
    onConversationChange?.(activeConversationId);
    if (!activeConversationId) {
      return;
    }
    if (skipNextLoadConvIdRef.current === activeConversationId) {
      skipNextLoadConvIdRef.current = null;
      return;
    }
    let active = true;
    Promise.resolve()
      .then(() => {
        if (active) setLoadingMessages(true);
        return fetchAgentConversationDetail(agent.id, activeConversationId, 200);
      })
      .then((detail) => {
        if (!active) return;
        setMessages(detail.messages);
        if (detail.conversation.timezone) {
          setTimezone(detail.conversation.timezone);
        }
        setStreamError(null);
      })
      .catch((err) => {
        if (!active) return;
        setStreamError(
          err instanceof Error ? err.message : "Failed to load conversation messages."
        );
      })
      .finally(() => {
        if (active) setLoadingMessages(false);
      });
    return () => {
      active = false;
    };
  }, [agent.id, activeConversationId, onConversationChange]);

  const refreshConversationsList = useCallback(async () => {
    const res = await fetchAgentConversations(agent.id, { limit: 100 });
    setConversations(res.items);
  }, [agent.id]);

  async function handleStartNewConversation() {
    if (isStreaming) return;
    setStreamError(null);
    try {
      const created = await createAgentConversationApi(agent.id, {
        project_id: projectId || null,
        document_id: documentId || null,
        timezone,
      });
      setConversations((prev) => [created, ...prev]);
      setActiveConversationId(created.id);
      setMessages([]);
      setStreamingContent("");
      setStreamingTools([]);
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Failed to create conversation.";
      setStreamError(msg);
      onToast({ title: msg, variant: "error" });
    }
  }

  async function handleDeleteConversation(conv: ApiAgentConversation) {
    if (isStreaming) return;
    try {
      await deleteAgentConversationApi(agent.id, conv.id);
      setConversations((prev) => {
        const remaining = prev.filter((c) => c.id !== conv.id);
        if (activeConversationId === conv.id) {
          const nextId = remaining[0]?.id ?? null;
          setActiveConversationId(nextId);
          if (!nextId) setMessages([]);
        }
        return remaining;
      });
      onToast({ title: `Deleted conversation "${conv.title}"`, variant: "default" });
    } catch (err) {
      onToast({
        title: err instanceof Error ? err.message : "Failed to delete conversation.",
        variant: "error",
      });
    }
  }

  async function submitUserMessage(textOverride?: string) {
    if (isStreaming) return;
    if (!agent.is_enabled) {
      setStreamError("This agent is disabled. Enable it from Configuration before sending messages.");
      return;
    }

    const trimmed = (textOverride ?? composerText).trim();
    if (!trimmed) return;

    setStreamError(null);
    if (!textOverride) setComposerText("");
    setIsStreaming(true);
    setStreamingContent("");
    setStreamingTools([]);

    let targetConvId = activeConversationId;
    if (!targetConvId) {
      try {
        const created = await createAgentConversationApi(agent.id, {
          project_id: projectId || null,
          document_id: documentId || null,
          timezone,
        });
        setConversations((prev) => [created, ...prev]);
        targetConvId = created.id;
        skipNextLoadConvIdRef.current = created.id;
        setActiveConversationId(created.id);
      } catch (err) {
        const msg =
          err instanceof Error ? err.message : "Failed to start conversation.";
        setStreamError(msg);
        setIsStreaming(false);
        return;
      }
    }

    tempMsgCounterRef.current += 1;
    const optimisticUserId = `temp-user-${tempMsgCounterRef.current}`;
    const optimisticUser: ApiAgentMessage = {
      id: optimisticUserId,
      conversation_id: targetConvId,
      owner_id: agent.owner_id,
      agent_id: agent.id,
      execution_id: null,
      role: "user",
      content: trimmed,
      status: "completed",
      provider: null,
      model: null,
      logical_model: null,
      used_rag: false,
      grounding_status: null,
      tools_used: [],
      tool_trace: [],
      citations: [],
      web_sources: [],
      token_usage: {},
      latency_ms: null,
      error_code: null,
      error_message: null,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUser]);

    const controller = new AbortController();
    abortControllerRef.current = controller;

    try {
      await streamAgentConversationMessageApi(
        agent.id,
        targetConvId,
        {
          content: trimmed,
          project_id: projectId || null,
          document_id: documentId || null,
          timezone,
        },
        {
          onStart: ({ user_message }) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === optimisticUserId ? user_message : m))
            );
          },
          onToolStart: (trace) => {
            setStreamingTools((prev) => [
              ...prev.filter((t) => t.tool !== trace.tool),
              trace,
            ]);
          },
          onToolResult: (trace) => {
            setStreamingTools((prev) => {
              const exists = prev.some((t) => t.tool === trace.tool);
              if (!exists) return [...prev, trace];
              return prev.map((t) => (t.tool === trace.tool ? trace : t));
            });
          },
          onDelta: (delta) => {
            setStreamingContent((prev) => prev + delta);
          },
          onComplete: (turn) => {
            setMessages((prev) => {
              const withoutTemp = prev.filter(
                (m) =>
                  m.id !== optimisticUserId &&
                  m.id !== turn.user_message.id &&
                  m.id !== turn.assistant_message.id
              );
              return [...withoutTemp, turn.user_message, turn.assistant_message];
            });
            setConversations((prev) => {
              const exists = prev.some((c) => c.id === turn.conversation.id);
              const nextList = exists
                ? prev.map((c) =>
                    c.id === turn.conversation.id ? turn.conversation : c
                  )
                : [turn.conversation, ...prev];
              return [...nextList].sort((a, b) => {
                const ta = new Date(a.last_message_at || a.created_at).getTime();
                const tb = new Date(b.last_message_at || b.created_at).getTime();
                return tb - ta;
              });
            });
          },
          onErrorEvent: (errPayload) => {
            if (errPayload.turn) {
              const turn = errPayload.turn;
              setMessages((prev) => {
                const withoutTemp = prev.filter(
                  (m) =>
                    m.id !== optimisticUserId &&
                    m.id !== turn.user_message.id &&
                    m.id !== turn.assistant_message.id
                );
                return [...withoutTemp, turn.user_message, turn.assistant_message];
              });
            }
            if (errPayload.error_message) {
              setStreamError(errPayload.error_message);
            }
          },
        },
        controller.signal
      );

      await refreshConversationsList();
      onTurnCompleted?.();
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setStreamError("Generation stopped by user.");
        // Re-sync messages cleanly if backend saved partial/cancelled state
        if (targetConvId) {
          fetchAgentConversationDetail(agent.id, targetConvId, 200)
            .then((d) => setMessages(d.messages))
            .catch(() => {});
        }
      } else {
        const msg =
          err instanceof Error ? err.message : "Failed to get agent response.";
        setStreamError(msg);
        onToast({ title: msg, variant: "error" });
      }
    } finally {
      abortControllerRef.current = null;
      setIsStreaming(false);
      setStreamingContent("");
      setStreamingTools([]);
    }
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitUserMessage();
    }
  }

  function handleStopStreaming() {
    abortControllerRef.current?.abort();
  }

  return (
    <Card className="w-full flex flex-col overflow-hidden h-[calc(100vh-8.25rem)] min-h-[540px]">
      {/* Compact Workspace Header */}
      <div className="shrink-0 border-b border-[var(--border-divider)] bg-[var(--bg-card)] px-4 py-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={onBack}
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Agents
            </Button>

            <button
              type="button"
              onClick={() => setSidebarOpen((v) => !v)}
              aria-label="Toggle conversation history"
              title="Toggle conversation history"
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <PanelLeft className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Threads ({conversations.length})</span>
            </button>

            <div className="flex items-center gap-2 min-w-0">
              <Bot className="h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
              <h2 className="truncate text-sm font-semibold text-[var(--text-primary)]">
                {agent.name}
              </h2>
              <TypeBadge label={agent.agent_type} />
              <span
                className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                  agent.is_enabled
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-400"
                    : "border-zinc-500/40 bg-zinc-500/10 text-[var(--text-muted)]"
                }`}
              >
                {agent.is_enabled ? "Enabled" : "Disabled"}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => void handleStartNewConversation()}
              disabled={isStreaming}
            >
              <Plus className="h-3.5 w-3.5" />
              New Conversation
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => onEditAgent(agent)}
            >
              <Pencil className="h-3.5 w-3.5" />
              Configure
            </Button>
          </div>
        </div>

        {/* Compact Configuration Summary */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
          <div className="flex flex-wrap items-center gap-2">
            <span>
              {agent.provider ?? "Auto Provider"} / {agent.model ?? "Default Model"}
            </span>
            <span>• Temp {agent.temperature}</span>
            <span>• Max {agent.max_output_tokens} tok</span>
            {agent.project_name && (
              <span className="inline-flex items-center gap-1 text-[var(--text-secondary)]">
                <FolderKanban className="h-3 w-3" />
                {agent.project_name}
              </span>
            )}
            {agent.enabled_tools.map((toolKey) => (
              <span
                key={toolKey}
                className="rounded border border-[var(--border-default)] bg-[var(--bg-recessed)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]"
              >
                {toolKey}
              </span>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setShowInstructions((v) => !v)}
            className="text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] underline underline-offset-2 cursor-pointer"
          >
            {showInstructions ? "Hide Instructions" : "View Instructions"}
          </button>
        </div>

        {showInstructions && (
          <div className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] px-3 py-2 text-[11px] text-[var(--text-muted)] whitespace-pre-wrap">
            {agent.system_prompt}
          </div>
        )}
      </div>

      {/* Main Conversational Body: Left Conversation Threads + Right Scrollable Chat */}
      <div className="flex-1 min-h-0 flex relative overflow-hidden">
        {sidebarOpen && (
          <aside
            aria-label="Agent conversations"
            className="w-64 shrink-0 border-r border-[var(--border-divider)] bg-[var(--bg-recessed)] flex flex-col min-h-0 max-md:absolute max-md:inset-y-0 max-md:left-0 max-md:z-20 max-md:shadow-xl"
          >
            <div className="flex items-center justify-between px-3 py-2.5 border-b border-[var(--border-divider)]">
              <span className="text-xs font-semibold text-[var(--text-secondary)]">
                Conversation History
              </span>
              <button
                type="button"
                onClick={() => void handleStartNewConversation()}
                disabled={isStreaming}
                title="Start new conversation"
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] text-[var(--text-primary)] hover:border-[var(--text-muted)] cursor-pointer disabled:opacity-50"
              >
                <Plus className="h-3 w-3" />
                New
              </button>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto p-2 space-y-1.5">
              {loadingConversations ? (
                <div className="space-y-2 p-1">
                  <Skeleton className="h-12 rounded-lg" />
                  <Skeleton className="h-12 rounded-lg" />
                </div>
              ) : conversations.length === 0 ? (
                <div className="px-2 py-6 text-center text-[11px] text-[var(--text-muted)]">
                  No conversations with {agent.name} yet. Send a message or click New to begin.
                </div>
              ) : (
                conversations.map((conv) => {
                  const selected = conv.id === activeConversationId;
                  return (
                    <div
                      key={conv.id}
                      className={`group flex items-start justify-between gap-1.5 rounded-lg border px-2.5 py-2 transition-colors ${
                        selected
                          ? "border-[var(--text-primary)] bg-[var(--bg-surface)]"
                          : "border-transparent hover:border-[var(--border-default)] hover:bg-[var(--bg-card)]/60"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          if (!isStreaming) {
                            setActiveConversationId(conv.id);
                          }
                        }}
                        className="min-w-0 flex-1 text-left cursor-pointer"
                      >
                        <p className="truncate text-xs font-medium text-[var(--text-primary)]">
                          {conv.title}
                        </p>
                        <p className="mt-0.5 text-[10px] text-[var(--text-muted)]">
                          {conv.message_count} msg{conv.message_count === 1 ? "" : "s"} •{" "}
                          {formatRelativeTime(conv.last_message_at || conv.created_at)}
                        </p>
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDeleteConversation(conv)}
                        aria-label={`Delete conversation ${conv.title}`}
                        title="Delete conversation"
                        className="rounded p-1 text-[var(--text-muted)] opacity-70 hover:bg-red-500/10 hover:text-red-400 hover:opacity-100 cursor-pointer"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </aside>
        )}

        {/* Right Chat Area */}
        <div className="flex-1 min-w-0 flex flex-col min-h-0 bg-[var(--bg-card)]">
          {/* Scrollable Message List */}
          <div
            data-testid="agent-chat-scroll"
            className="flex-1 min-h-0 overflow-y-auto px-4 py-4 space-y-4"
          >
            {loadingMessages ? (
              <div className="space-y-3">
                <Skeleton className="h-16 w-2/3 rounded-xl" />
                <Skeleton className="h-28 w-4/5 rounded-xl" />
              </div>
            ) : messages.length === 0 && !isStreaming ? (
              <div className="py-8">
                <EmptyState
                  icon={<MessageSquare className="h-5 w-5" />}
                  title={`Chat with ${agent.name}`}
                  description={
                    agent.description ||
                    "Ask multi-turn questions, request follow-ups or revisions, query workspace documents, or look up current date/time and live web information."
                  }
                  action={
                    <div className="flex flex-wrap items-center justify-center gap-2">
                      {[
                        "What is the current date and time?",
                        "Explain your available tools and how you can help.",
                      ].map((prompt) => (
                        <button
                          key={prompt}
                          type="button"
                          onClick={() => void submitUserMessage(prompt)}
                          disabled={!agent.is_enabled}
                          className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-1.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--text-primary)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                        >
                          <Sparkles className="mr-1 inline h-3 w-3" />
                          {prompt}
                        </button>
                      ))}
                    </div>
                  }
                />
              </div>
            ) : (
              messages.map((msg) => {
                if (msg.role === "user") {
                  return (
                    <div key={msg.id} className="flex justify-end">
                      <div className="max-w-[85%] rounded-2xl rounded-br-sm border border-[var(--border-default)] bg-[var(--bg-surface)] px-4 py-2.5 space-y-1">
                        <p className="text-xs leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap break-words">
                          {msg.content}
                        </p>
                        <p className="text-[10px] text-[var(--text-muted)] text-right">
                          {new Date(msg.created_at).toLocaleTimeString([], {
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
                        </p>
                      </div>
                    </div>
                  );
                }

                const webSources: ApiAgentWebCitation[] = msg.web_sources ?? [];
                return (
                  <div key={msg.id} className="flex justify-start">
                    <div className="w-full max-w-[94%] rounded-2xl rounded-bl-sm border border-[var(--border-default)] bg-[var(--bg-recessed)] px-4 py-3 space-y-3">
                      {/* Assistant Turn Metadata */}
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] pb-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold text-[var(--text-primary)]">
                            {agent.name}
                          </span>
                          <ExecutionStatusBadge status={msg.status} />
                          {msg.used_rag && (
                            <TypeBadge
                              label={`RAG: ${msg.grounding_status ?? "grounded"}`}
                            />
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-2.5 text-[10px] text-[var(--text-muted)]">
                          {msg.provider && (
                            <span>
                              {msg.provider} / {msg.logical_model ?? msg.model}
                            </span>
                          )}
                          {msg.latency_ms != null && (
                            <span>{Math.round(msg.latency_ms)} ms</span>
                          )}
                          {msg.token_usage?.total_tokens != null && (
                            <span>{msg.token_usage.total_tokens} tok</span>
                          )}
                          <span>
                            {new Date(msg.created_at).toLocaleTimeString([], {
                              hour: "2-digit",
                              minute: "2-digit",
                            })}
                          </span>
                        </div>
                      </div>

                      {/* Tools Executed */}
                      {msg.tool_trace && msg.tool_trace.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {msg.tool_trace.map((trace, idx) => (
                            <span
                              key={`${trace.tool}-${idx}`}
                              title={trace.detail}
                              className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)]"
                            >
                              {trace.status === "completed" ? (
                                <CheckCircle2 className="h-3 w-3 text-emerald-400 shrink-0" />
                              ) : (
                                <Terminal className="h-3 w-3 text-[var(--text-muted)] shrink-0" />
                              )}
                              <span className="font-medium">{trace.tool}</span>
                              <span className="text-[var(--text-muted)] max-w-[240px] truncate">
                                — {trace.detail}
                              </span>
                            </span>
                          ))}
                        </div>
                      )}

                      {/* Markdown Answer */}
                      <div className="min-w-0 text-[13px]">
                        <MarkdownRenderer content={msg.content} />
                      </div>

                      {/* Internal Document Citations */}
                      {msg.citations && msg.citations.length > 0 && (
                        <div className="space-y-1.5 border-t border-[var(--border-divider)] pt-2">
                          <span className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--text-secondary)]">
                            <FileText className="h-3.5 w-3.5" />
                            Internal Document Citations ({msg.citations.length})
                          </span>
                          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                            {msg.citations.map((cit, idx) => (
                              <div
                                key={`${cit.chunk_id}-${idx}`}
                                className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[11px]"
                              >
                                <span className="truncate font-medium text-[var(--text-primary)]">
                                  [{cit.citation_id}] {cit.document_name}
                                </span>
                                <span className="shrink-0 text-[var(--text-muted)]">
                                  #{cit.chunk_index}
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* External Web Citations */}
                      {webSources.length > 0 && (
                        <div className="space-y-1.5 border-t border-[var(--border-divider)] pt-2">
                          <span className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--text-secondary)]">
                            <Globe className="h-3.5 w-3.5" />
                            External Web Sources ({webSources.length})
                          </span>
                          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                            {webSources.map((src, idx) =>
                              isSafeHttpUrl(src.url) ? (
                                <a
                                  key={`${src.citation_id}-${idx}`}
                                  href={src.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="flex items-start justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-2 text-[11px] hover:border-[var(--text-primary)] transition-colors"
                                >
                                  <div className="min-w-0">
                                    <p className="truncate font-medium text-[var(--text-primary)]">
                                      [{src.citation_id}] {src.title}
                                    </p>
                                    <p className="truncate text-[10px] text-[var(--text-muted)]">
                                      {src.url}
                                      {src.published_at ? ` • ${src.published_at}` : ""}
                                    </p>
                                  </div>
                                  <ExternalLink className="mt-0.5 h-3 w-3 shrink-0 text-[var(--text-muted)]" />
                                </a>
                              ) : null
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })
            )}

            {/* Live Streaming Indicator & Partial Answer */}
            {isStreaming && (
              <div className="flex justify-start">
                <div className="w-full max-w-[94%] rounded-2xl rounded-bl-sm border border-[var(--border-default)] bg-[var(--bg-recessed)] px-4 py-3 space-y-2.5">
                  <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                    <Clock className="h-3.5 w-3.5 animate-spin" />
                    <span>
                      {streamingContent
                        ? `${agent.name} is responding...`
                        : streamingTools.length > 0
                        ? `Executing tools for ${agent.name}...`
                        : `${agent.name} is thinking...`}
                    </span>
                  </div>

                  {streamingTools.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {streamingTools.map((trace, idx) => (
                        <span
                          key={`${trace.tool}-live-${idx}`}
                          className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)]"
                        >
                          {trace.status === "running" ? (
                            <Clock className="h-3 w-3 animate-spin" />
                          ) : (
                            <CheckCircle2 className="h-3 w-3 text-emerald-400" />
                          )}
                          {trace.tool}: {trace.detail}
                        </span>
                      ))}
                    </div>
                  )}

                  {streamingContent ? (
                    <div className="min-w-0 text-[13px]">
                      <MarkdownRenderer content={streamingContent} />
                    </div>
                  ) : (
                    <div className="space-y-1.5">
                      <Skeleton className="h-3.5 w-3/4 rounded" />
                      <Skeleton className="h-3.5 w-1/2 rounded" />
                    </div>
                  )}
                </div>
              </div>
            )}

            <div ref={chatBottomRef} />
          </div>

          {/* Fixed Bottom Composer */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submitUserMessage();
            }}
            className="shrink-0 border-t border-[var(--border-divider)] bg-[var(--bg-card)] p-3 space-y-2"
          >
            {streamError && (
              <div
                role="alert"
                className="flex items-center gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-1.5 text-xs text-red-400"
              >
                <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{streamError}</span>
              </div>
            )}

            {/* Slim Scope & Timezone Controls */}
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <select
                aria-label="Conversation project scope"
                value={projectId}
                onChange={(e) => {
                  setProjectId(e.target.value);
                  setDocumentId("");
                }}
                className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)] focus:border-[var(--text-primary)] focus:outline-none"
              >
                <option value="">
                  {agent.project_name
                    ? `Project: ${agent.project_name}`
                    : "Scope: All Projects"}
                </option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>

              <select
                aria-label="Conversation target document"
                value={documentId}
                onChange={(e) => setDocumentId(e.target.value)}
                className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)] focus:border-[var(--text-primary)] focus:outline-none max-w-[200px]"
              >
                <option value="">All Accessible Docs</option>
                {scopedDocuments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>

              <select
                aria-label="Agent timezone"
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)] focus:border-[var(--text-primary)] focus:outline-none"
              >
                {TIMEZONE_OPTIONS.map((tz) => (
                  <option key={tz} value={tz}>
                    TZ: {tz}
                  </option>
                ))}
              </select>

              {activeConversation && (
                <span className="ml-auto hidden sm:inline text-[10px] text-[var(--text-muted)]">
                  Thread: {activeConversation.title}
                </span>
              )}
            </div>

            <div className="flex items-end gap-2">
              <textarea
                aria-label="Message agent"
                rows={2}
                value={composerText}
                onChange={(e) => setComposerText(e.target.value)}
                onKeyDown={handleKeyDown}
                disabled={isStreaming || !agent.is_enabled}
                placeholder={
                  agent.is_enabled
                    ? `Message ${agent.name}... (Enter to send, Shift+Enter for new line)`
                    : "Enable this agent to send messages."
                }
                className="flex-1 resize-none rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--text-primary)] focus:outline-none disabled:opacity-60"
              />

              {isStreaming ? (
                <Button
                  type="button"
                  size="sm"
                  variant="danger"
                  onClick={handleStopStreaming}
                  className="h-10 shrink-0"
                >
                  <Square className="h-3.5 w-3.5" />
                  Stop
                </Button>
              ) : (
                <Button
                  type="submit"
                  size="sm"
                  variant="primary"
                  disabled={!composerText.trim() || !agent.is_enabled}
                  className="h-10 shrink-0"
                >
                  <SendHorizontal className="h-3.5 w-3.5" />
                  Send
                </Button>
              )}
            </div>
          </form>
        </div>
      </div>
    </Card>
  );
}

export function AgentConversationWorkspace(
  props: AgentConversationWorkspaceProps
) {
  return <WorkspaceBody key={props.agent.id} {...props} />;
}
