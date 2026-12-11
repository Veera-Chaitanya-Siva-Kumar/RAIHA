"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  Check,
  Copy,
  FileText,
  Paperclip,
  RotateCw,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { RaihaMiniMark } from "@/components/brand/RaihaWordmark";
import {
  MarkdownRenderer,
  renderInlineMarkdown,
} from "@/components/chat/MarkdownRenderer";
import type { ChatMessage } from "@/types";

interface MessageBubbleProps {
  message: ChatMessage;
  onCopy: (content: string) => void;
  onFeedback: (id: string, feedback: "up" | "down" | null) => void;
  onRegenerate: (id: string) => void;
  onRetry?: (message: ChatMessage) => void;
  isGenerating?: boolean;
}

export function MessageBubble({
  message,
  onCopy,
  onFeedback,
  onRegenerate,
  onRetry,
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
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#252A30] bg-[#15191D] px-2.5 py-1 text-[11px] text-[#D8DDE2]"
                >
                  <Paperclip className="h-3 w-3 text-[#858D96]" />
                  {att.name}
                </span>
              ))}
            </div>
          )}

          <div className="rounded-xl border border-[#252A30] bg-[#15191D] px-4 py-2.5 text-[13.5px] leading-relaxed text-[#F5F5F5]">
            {message.content}
          </div>
        </div>

        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[#252A30] bg-[#1D2227] text-[11px] font-semibold text-[#F5F5F5]">
          VC
        </div>
      </div>
    );
  }

  // Split optional plain-text intro line for the sleek structured card layout seen in AI Chat.png,
  // while leaving Markdown headings, lists, blockquotes, tables, and code fences intact.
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

  async function handleCopy() {
    await navigator.clipboard.writeText(message.content);
    onCopy(message.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="flex items-start gap-3">
      {/* Assistant Circular RAIHA Avatar */}
      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[#252A30] bg-[#080A0C] p-1.5">
        <RaihaMiniMark className="w-full h-auto" />
      </div>

      {/* Structured Assistant Card */}
      <div className="min-w-0 flex-1 max-w-[92%]">
        <div className="overflow-hidden rounded-xl border border-[#252A30] bg-[#12161A]">
          {introLine && (
            <div className="border-b border-[#1D2227] bg-[#15191D] px-4 py-3 text-[13.5px] text-[#F5F5F5]">
              {renderInlineMarkdown(introLine)}
            </div>
          )}

          <div className="px-4 py-3.5 sm:px-5 sm:py-4">
            {message.error ? (
              <div className="rounded-lg border border-[#EF4444]/30 bg-[#15191D] px-3.5 py-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-2.5">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#EF4444]" />
                    <div className="space-y-1">
                      <p className="text-[13px] font-medium text-[#F5F5F5]">
                        {message.error.message}
                      </p>
                      {typeof message.error.status === "number" &&
                        message.error.status > 0 && (
                          <p className="text-[11px] text-[#858D96]">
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
                      className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[#252A30] bg-[#101316] px-2.5 py-1 text-xs font-medium text-[#F5F5F5] transition-colors hover:border-[#D8DDE2]/60 hover:bg-[#1D2227] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                    >
                      <RotateCw className="h-3 w-3" />
                      <span>Retry</span>
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <>
                <MarkdownRenderer content={bodyContent} />

                {message.grounding &&
                  (message.grounding.insufficientEvidence ||
                    message.grounding.hasIssues ||
                    message.grounding.groundingStatus === "partially_grounded" ||
                    message.grounding.warnings.length > 0 ||
                    message.grounding.rejectedCitationIds.length > 0) && (
                    <div className="mt-3.5 rounded-lg border border-[#252A30] bg-[#15191D] px-3.5 py-2.5 text-xs">
                      <div className="flex items-center gap-2 font-medium text-[#F5F5F5]">
                        <span className="h-1.5 w-1.5 rounded-full bg-[#F59E0B]" />
                        <span>
                          {message.grounding.insufficientEvidence
                            ? "Insufficient Evidence"
                            : "Partially Grounded"}
                        </span>
                      </div>
                      {message.grounding.insufficientEvidence && (
                        <p className="mt-1 text-[11.5px] leading-relaxed text-[#B7BDC4]">
                          The uploaded or selected documents did not provide enough verified information to fully answer this question.
                        </p>
                      )}
                      {message.grounding.warnings.length > 0 && (
                        <ul className="mt-1.5 space-y-0.5 text-[11px] text-[#858D96]">
                          {message.grounding.warnings.map((warning, idx) => (
                            <li key={`${warning}-${idx}`}>• {warning}</li>
                          ))}
                        </ul>
                      )}
                      {message.grounding.rejectedCitationIds.length > 0 && (
                        <p className="mt-1 text-[11px] text-[#858D96]">
                          Unverified references excluded:{" "}
                          {message.grounding.rejectedCitationIds.join(", ")}
                        </p>
                      )}
                    </div>
                  )}

                {message.citations && message.citations.length > 0 && (
                  <div className="mt-3.5 border-t border-[#1D2227] pt-3">
                    <p className="mb-2 text-[10.5px] font-medium uppercase tracking-wider text-[#858D96]">
                      Verified Sources ({message.citations.length})
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {message.citations.map((cit) => {
                        const pageLabel =
                          cit.pageNumbers.length === 1
                            ? `p. ${cit.pageNumbers[0]}`
                            : cit.pageNumbers.length > 1
                              ? `pp. ${cit.pageNumbers.join(", ")}`
                              : null;

                        return (
                          <div
                            key={`${cit.citationId}-${cit.chunkId}`}
                            className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-[#252A30] bg-[#15191D] px-2.5 py-1 text-[11px] text-[#B7BDC4]"
                          >
                            <FileText className="h-3 w-3 shrink-0 text-[#858D96]" />
                            <span className="font-mono text-[10.5px] font-medium text-[#F5F5F5]">
                              [{cit.citationId}]
                            </span>
                            <span className="truncate font-medium text-[#D8DDE2]">
                              {cit.documentName}
                            </span>
                            {pageLabel && (
                              <span className="shrink-0 text-[#858D96]">
                                · {pageLabel}
                              </span>
                            )}
                            <span className="shrink-0 text-[#858D96]">
                              · Chunk {cit.chunkIndex}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </>
            )}

            {/* Action toolbar */}
            <div className="mt-4 flex items-center gap-3 border-t border-[#1D2227] pt-3 text-[#858D96]">
              <button
                type="button"
                onClick={handleCopy}
                title="Copy response"
                aria-label="Copy response"
                className="rounded p-1 transition-colors hover:bg-[#1D2227] hover:text-[#F5F5F5] cursor-pointer"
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
                className={`rounded p-1 transition-colors hover:bg-[#1D2227] cursor-pointer ${
                  message.feedback === "up"
                    ? "text-[#10B981]"
                    : "hover:text-[#F5F5F5]"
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
                className={`rounded p-1 transition-colors hover:bg-[#1D2227] cursor-pointer ${
                  message.feedback === "down"
                    ? "text-[#EF4444]"
                    : "hover:text-[#F5F5F5]"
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
                className="rounded p-1 transition-colors hover:bg-[#1D2227] hover:text-[#F5F5F5] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
              >
                <RotateCw className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
