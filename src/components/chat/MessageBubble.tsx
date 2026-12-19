"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  Check,
  Clock,
  Copy,
  Database,
  ExternalLink,
  FileText,
  FolderOpen,
  Globe,
  Loader2,
  Paperclip,
  RotateCw,
  Search,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { RaihaMiniMark } from "@/components/brand/RaihaWordmark";
import {
  MarkdownRenderer,
  renderInlineMarkdown,
} from "@/components/chat/MarkdownRenderer";
import { formatToolDisplayName, isSafeHttpUrl } from "@/lib/chat/chatMappers";
import type { ChatMessage } from "@/types";

interface MessageBubbleProps {
  message: ChatMessage;
  onCopy: (content: string) => void;
  onFeedback: (id: string, feedback: "up" | "down" | null) => void;
  onRegenerate: (id: string) => void;
  onRetry?: (message: ChatMessage) => void;
  onInspectCitation?: (documentId: string) => void;
  userInitials?: string;
  isGenerating?: boolean;
}

function renderToolIcon(toolName: string, isRunning: boolean) {
  if (isRunning) {
    return <Loader2 className="h-3 w-3 animate-spin" />;
  }
  switch (toolName) {
    case "current_datetime":
      return <Clock className="h-3 w-3" />;
    case "web_search":
      return <Globe className="h-3 w-3" />;
    case "document_rag":
    case "semantic_search":
      return <Database className="h-3 w-3" />;
    case "project_context":
      return <FolderOpen className="h-3 w-3" />;
    default:
      return <Search className="h-3 w-3" />;
  }
}

export function MessageBubble({
  message,
  onCopy,
  onFeedback,
  onRegenerate,
  onRetry,
  onInspectCitation,
  userInitials = "VC",
  isGenerating = false,
}: MessageBubbleProps) {
  const [copied, setCopied] = useState(false);

  if (message.role === "user") {
    return (
      <div className="flex items-start justify-end gap-3">
        <div className="max-w-[82%] space-y-2">
          {message.attachments && message.attachments.length > 0 && (
            <div className="flex flex-wrap justify-end gap-1.5">
              {message.attachments.map((att, idx) => (
                <span
                  key={`${att.name}-${idx}`}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)]"
                >
                  <Paperclip className="h-3 w-3 text-[var(--text-muted)]" />
                  {att.name}
                </span>
              ))}
            </div>
          )}

          <div className="rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)] px-4 py-2.5 text-[13.5px] leading-relaxed text-[var(--text-strong)] whitespace-pre-wrap">
            {message.content}
          </div>
        </div>

        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-border)] bg-[var(--bg-hover)] text-[11px] font-semibold text-[var(--text-strong)]">
          {userInitials}
        </div>
      </div>
    );
  }

  const lines = message.content.split("\n");
  const firstLine = lines[0]?.trim() ?? "";
  const isMarkdownBlockFirstLine = /^(#{1,4}\s|[-*+]\s|\d+[.)]\s|>\s|```|~~~|\|)/.test(
    firstLine
  );
  const hasIntroSplit =
    lines.length > 2 &&
    !isMarkdownBlockFirstLine &&
    firstLine.endsWith(":") &&
    lines[1].trim() === "";
  const introLine = hasIntroSplit ? lines[0] : null;
  const bodyContent = hasIntroSplit ? lines.slice(2).join("\n") : message.content;

  const toolTraces =
    message.toolTrace && message.toolTrace.length > 0
      ? message.toolTrace
      : (message.toolsUsed ?? []).map((t) => ({
          tool: t,
          status: "completed",
          detail: "",
        }));

  const safeWebSources = (message.webSources ?? []).filter((src) =>
    isSafeHttpUrl(src.url)
  );

  async function handleCopy() {
    await navigator.clipboard.writeText(message.content);
    onCopy(message.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="flex items-start gap-3">
      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-border)] bg-[var(--bg-main)] p-1.5">
        <RaihaMiniMark className="w-full h-auto" />
      </div>

      <div className="min-w-0 flex-1 max-w-[92%]">
        <div className="overflow-hidden rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-card-chat)] backdrop-blur-sm">
          {introLine && (
            <div className="border-b border-[var(--border-divider)] bg-[var(--bg-surface)] px-4 py-3 text-[13.5px] text-[var(--text-primary)]">
              {renderInlineMarkdown(introLine)}
            </div>
          )}

          {toolTraces.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--border-divider)] bg-[var(--bg-surface)]/55 px-4 py-2">
              {toolTraces.map((trace, idx) => {
                const isRunning = trace.status === "running";
                const isFailed = trace.status === "failed" || trace.status === "error";
                return (
                  <span
                    key={`${trace.tool}-${idx}`}
                    title={trace.detail || undefined}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10.5px] ${
                      isFailed
                        ? "border-[#EF4444]/35 bg-[#EF4444]/10 text-[#EF4444]"
                        : isRunning
                          ? "border-[var(--border-active)] bg-[var(--bg-hover)] text-[var(--text-primary)]"
                          : "border-[var(--border-default)] bg-[var(--bg-main)] text-[var(--text-body)]"
                    }`}
                  >
                    {renderToolIcon(trace.tool, isRunning)}
                    <span>{formatToolDisplayName(trace.tool)}</span>
                    {trace.detail && trace.status === "completed" && (
                      <span className="text-[var(--text-muted)]">· {trace.detail}</span>
                    )}
                  </span>
                );
              })}
            </div>
          )}

          <div className="px-4 py-3.5 sm:px-5 sm:py-4">
            {message.error ? (
              <div className="rounded-lg border border-[#EF4444]/30 bg-[var(--bg-surface)] px-3.5 py-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-2.5">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#EF4444]" />
                    <div className="space-y-1">
                      <p className="text-[13px] font-medium text-[var(--text-primary)]">
                        {message.error.message}
                      </p>
                      {typeof message.error.status === "number" &&
                        message.error.status > 0 && (
                          <p className="text-[11px] text-[var(--text-muted)]">
                            HTTP {message.error.status}
                          </p>
                        )}
                    </div>
                  </div>
                  {onRetry &&
                    message.error.status !== 401 &&
                    message.error.status !== 403 && (
                      <button
                        type="button"
                        disabled={isGenerating}
                        onClick={() => onRetry(message)}
                        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-card)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--border-active)]/60 hover:bg-[var(--bg-hover)] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                      >
                        <RotateCw className="h-3 w-3" />
                        <span>Retry</span>
                      </button>
                    )}
                </div>
              </div>
            ) : (
              <>
                {message.isStreaming && !bodyContent.trim() ? (
                  <div className="flex items-center gap-2 text-[13px] text-[var(--text-muted)]">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>Thinking and verifying context...</span>
                  </div>
                ) : (
                  <MarkdownRenderer content={bodyContent} />
                )}

                {message.grounding &&
                  (message.grounding.insufficientEvidence ||
                    message.grounding.hasIssues ||
                    message.grounding.groundingStatus === "partially_grounded" ||
                    message.grounding.warnings.length > 0 ||
                    message.grounding.rejectedCitationIds.length > 0) && (
                    <div className="mt-3.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs">
                      <div className="flex items-center gap-2 font-medium text-[var(--text-primary)]">
                        <span className="h-1.5 w-1.5 rounded-full bg-[#F59E0B]" />
                        <span>
                          {message.grounding.insufficientEvidence
                            ? "Insufficient Document Evidence"
                            : "Partially Grounded"}
                        </span>
                      </div>
                      {message.grounding.insufficientEvidence && (
                        <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--text-body)]">
                          The uploaded or selected documents did not provide enough verified information to fully answer this question.
                        </p>
                      )}
                      {message.grounding.warnings.length > 0 && (
                        <ul className="mt-1.5 space-y-0.5 text-[11px] text-[var(--text-muted)]">
                          {message.grounding.warnings.map((warning, idx) => (
                            <li key={`${warning}-${idx}`}>• {warning}</li>
                          ))}
                        </ul>
                      )}
                      {message.grounding.rejectedCitationIds.length > 0 && (
                        <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                          Unverified references excluded:{" "}
                          {message.grounding.rejectedCitationIds.join(", ")}
                        </p>
                      )}
                    </div>
                  )}

                {message.citations && message.citations.length > 0 && (
                  <div
                    data-testid="internal-citations-section"
                    className="mt-3.5 border-t border-[var(--border-divider)] pt-3"
                  >
                    <p className="mb-2 text-[10.5px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Internal Document Citations ({message.citations.length})
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {message.citations.map((cit) => {
                        const pageLabel =
                          cit.pageNumbers.length === 1
                            ? `p. ${cit.pageNumbers[0]}`
                            : cit.pageNumbers.length > 1
                              ? `pp. ${cit.pageNumbers.join(", ")}`
                              : null;

                        const content = (
                          <>
                            <FileText className="h-3 w-3 shrink-0 text-[var(--text-muted)]" />
                            <span className="font-mono text-[10.5px] font-medium text-[var(--text-primary)]">
                              [{cit.citationId}]
                            </span>
                            <span className="truncate font-medium text-[var(--text-secondary)]">
                              {cit.documentName}
                            </span>
                            {pageLabel && (
                              <span className="shrink-0 text-[var(--text-muted)]">
                                · {pageLabel}
                              </span>
                            )}
                            <span className="shrink-0 text-[var(--text-muted)]">
                              · Chunk {cit.chunkIndex}
                            </span>
                          </>
                        );

                        return onInspectCitation ? (
                          <button
                            key={`${cit.citationId}-${cit.chunkId}`}
                            type="button"
                            onClick={() => onInspectCitation(cit.documentId)}
                            className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-2.5 py-1 text-[11px] text-[var(--text-body)] transition-colors hover:border-[var(--cosmic-rim-active)] hover:bg-[var(--bg-hover)] cursor-pointer"
                          >
                            {content}
                          </button>
                        ) : (
                          <div
                            key={`${cit.citationId}-${cit.chunkId}`}
                            className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-2.5 py-1 text-[11px] text-[var(--text-body)]"
                          >
                            {content}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {safeWebSources.length > 0 && (
                  <div
                    data-testid="external-web-sources-section"
                    className="mt-3.5 border-t border-[var(--border-divider)] pt-3"
                  >
                    <p className="mb-2 text-[10.5px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      External Web Sources ({safeWebSources.length})
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {safeWebSources.map((src, idx) => (
                        <a
                          key={`${src.citation_id}-${idx}`}
                          href={src.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-2.5 py-1 text-[11px] text-[var(--text-body)] transition-colors hover:border-[var(--cosmic-rim-active)] hover:bg-[var(--bg-hover)]"
                        >
                          <Globe className="h-3 w-3 shrink-0 text-[var(--text-muted)]" />
                          <span className="font-mono text-[10.5px] font-medium text-[var(--text-primary)]">
                            [{src.citation_id}]
                          </span>
                          <span className="truncate font-medium text-[var(--text-secondary)] max-w-[220px]">
                            {src.title}
                          </span>
                          {src.published_at && (
                            <span className="shrink-0 text-[var(--text-muted)]">
                              · {src.published_at}
                            </span>
                          )}
                          <ExternalLink className="h-3 w-3 shrink-0 text-[var(--text-muted)]" />
                        </a>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}

            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-divider)] pt-3 text-[var(--text-muted)]">
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={handleCopy}
                  title="Copy response"
                  aria-label="Copy response"
                  className="rounded p-1 transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  {copied ? (
                    <Check className="h-3.5 w-3.5 text-[#10B981]" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                </button>

                <button
                  type="button"
                  onClick={() =>
                    onFeedback(
                      message.id,
                      message.feedback === "up" ? null : "up"
                    )
                  }
                  title="Helpful response"
                  aria-label="Helpful response"
                  className={`rounded p-1 transition-colors hover:bg-[var(--bg-hover)] cursor-pointer ${
                    message.feedback === "up"
                      ? "text-[#10B981]"
                      : "hover:text-[var(--text-primary)]"
                  }`}
                >
                  <ThumbsUp className="h-3.5 w-3.5" />
                </button>

                <button
                  type="button"
                  onClick={() =>
                    onFeedback(
                      message.id,
                      message.feedback === "down" ? null : "down"
                    )
                  }
                  title="Unhelpful response"
                  aria-label="Unhelpful response"
                  className={`rounded p-1 transition-colors hover:bg-[var(--bg-hover)] cursor-pointer ${
                    message.feedback === "down"
                      ? "text-[#EF4444]"
                      : "hover:text-[var(--text-primary)]"
                  }`}
                >
                  <ThumbsDown className="h-3.5 w-3.5" />
                </button>

                <button
                  type="button"
                  disabled={isGenerating}
                  onClick={() => onRegenerate(message.id)}
                  title="Regenerate response"
                  aria-label="Regenerate response"
                  className="rounded p-1 transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  <RotateCw className="h-3.5 w-3.5" />
                </button>
              </div>

              {(message.provider || message.model || message.latencyMs) && (
                <div className="flex flex-wrap items-center gap-2 text-[10.5px] text-[var(--text-muted)]">
                  {(message.provider || message.model) && (
                    <span className="font-mono">
                      {[message.provider, message.model].filter(Boolean).join(" / ")}
                    </span>
                  )}
                  {typeof message.latencyMs === "number" && (
                    <span>· {(message.latencyMs / 1000).toFixed(1)}s</span>
                  )}
                  {typeof message.totalTokens === "number" && message.totalTokens > 0 && (
                    <span>· {message.totalTokens} tok</span>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
