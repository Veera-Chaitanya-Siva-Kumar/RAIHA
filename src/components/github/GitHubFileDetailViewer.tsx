"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Ban,
  Check,
  Copy,
  FileCode2,
  FileText,
  Lock,
  RotateCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import type {
  ApiGitHubRepositoryFileContentResponse,
  ApiGitHubRepositoryFileDetailResponse,
} from "@/lib/api/types";
import {
  getClassificationRoleTags,
  getFileBaseName,
  type ParsedGitHubFileError,
} from "@/lib/github/githubHelpers";
import { formatFileSize } from "@/utils/format";

interface GitHubFileDetailViewerProps {
  selectedFileSummary: { id: string; path: string } | null;
  detail: ApiGitHubRepositoryFileDetailResponse | null;
  detailLoading: boolean;
  detailError: ParsedGitHubFileError | null;
  content: ApiGitHubRepositoryFileContentResponse | null;
  contentLoading: boolean;
  contentError: ParsedGitHubFileError | null;
  onRetry: () => void;
  onReloadSnapshot: () => void;
  layoutMode?: "panel" | "card";
  onBackToList?: () => void;
}

function renderTokenizedCodeLine(line: string): React.ReactNode {
  const trimmed = line.trimStart();
  if (trimmed.startsWith("//") || trimmed.startsWith("#")) {
    return <span className="italic text-[var(--text-muted)]">{line}</span>;
  }

  const parts = line.split(
    /(\b(?:import|from|export|const|let|var|async|await|def|class|return|function|type|interface|struct|fn|pub|if|else|for|while|try|except|finally|raise)\b|"[^"]*"|'[^']*'|`[^`]*`)/g
  );

  return parts.map((part, idx) => {
    if (
      /^(import|from|export|const|let|var|async|await|def|class|return|function|type|interface|struct|fn|pub|if|else|for|while|try|except|finally|raise)$/.test(
        part
      )
    ) {
      return (
        <span key={idx} className="font-medium text-[var(--text-strong)]">
          {part}
        </span>
      );
    }
    if (
      (part.startsWith('"') && part.endsWith('"')) ||
      (part.startsWith("'") && part.endsWith("'")) ||
      (part.startsWith("`") && part.endsWith("`"))
    ) {
      return (
        <span key={idx} className="text-[var(--code-string-text)]">
          {part}
        </span>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

function describeUnavailableReason(
  detail: ApiGitHubRepositoryFileDetailResponse | null
): string {
  if (!detail) {
    return "Sanitized text content is not available for this entry.";
  }
  if (detail.redaction_status === "quarantined") {
    return "This file was quarantined because secret redaction verification failed closed.";
  }
  if (detail.is_binary) {
    return "Binary file content preview is disabled; only indexed metadata is available.";
  }
  if (detail.is_symlink) {
    return "Symbolic links are stored as metadata entries only and are never dereferenced.";
  }
  if (detail.is_submodule) {
    return "Git submodules are recorded as pinned commit leaves and cannot be previewed.";
  }
  if (detail.skip_reason === "sensitive_file") {
    return "This file matched a sensitive-file exclusion policy and its contents were not stored.";
  }
  if (detail.skip_reason === "oversize") {
    return "This file exceeded the repository retrieval byte limit and was skipped.";
  }
  if (detail.retrieval_status !== "retrieved") {
    return `Content was not retrieved (status: ${detail.retrieval_status}${detail.skip_reason ? `, reason: ${detail.skip_reason}` : ""}).`;
  }
  return "Sanitized text content is unavailable for this repository file.";
}

export function GitHubFileDetailViewer({
  selectedFileSummary,
  detail,
  detailLoading,
  detailError,
  content,
  contentLoading,
  contentError,
  onRetry,
  onReloadSnapshot,
  layoutMode = "card",
  onBackToList,
}: GitHubFileDetailViewerProps) {
  const [copiedPathKey, setCopiedPathKey] = useState<string | null>(null);
  const isPanel = layoutMode === "panel";

  if (!selectedFileSummary) {
    const emptyNode = (
      <EmptyState
        icon={<FileCode2 className="h-5 w-5" />}
        title="Select a Repository File"
        description="Choose any file from the directory tree or file explorer to inspect its classification metadata, safe redaction summary, and sanitized source content."
        action={
          onBackToList ? (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={onBackToList}
              className="lg:hidden"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to File Explorer
            </Button>
          ) : undefined
        }
      />
    );

    if (isPanel) {
      return (
        <div
          className="flex h-full min-h-[280px] min-w-0 flex-1 flex-col items-center justify-center bg-[var(--bg-card)] p-5"
          data-testid="file-preview-empty"
        >
          {emptyNode}
        </div>
      );
    }

    return <Card className="p-5">{emptyNode}</Card>;
  }

  const activeFileId = detail?.id || selectedFileSummary.id;
  const fileName = getFileBaseName(detail?.path || selectedFileSummary.path);
  const fullPath = detail?.path || selectedFileSummary.path;
  const cls = detail?.classification || null;
  const roleTags = getClassificationRoleTags(cls);
  const copied = copiedPathKey === `${activeFileId}:${content?.content.length ?? 0}`;

  async function handleCopyCode() {
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content.content);
      setCopiedPathKey(`${activeFileId}:${content.content.length}`);
      setTimeout(() => setCopiedPathKey(null), 1800);
    } catch {
      // Clipboard API unavailable in restricted context
    }
  }

  const lines = content && content.content.length > 0 ? content.content.split("\n") : [];

  const viewerInner = (
    <>
      {/* Header */}
      <div className="flex shrink-0 flex-col gap-2.5 border-b border-[var(--border-divider)] px-4 py-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            {onBackToList && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={onBackToList}
                className="mr-0.5 -ml-1.5 h-7 px-2 lg:hidden"
                aria-label="Back to file explorer"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                <span>Files</span>
              </Button>
            )}
            <FileText className="h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
            <h3 className="truncate text-sm font-semibold text-[var(--text-primary)]">
              {fileName}
            </h3>
            {cls?.language && <TypeBadge label={cls.language} />}
            {cls?.category && <TypeBadge label={cls.category} />}
            {detail?.redaction_status === "redacted" && (
              <span className="inline-flex items-center gap-1 rounded-md border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 text-[11px] font-medium text-[#F59E0B]">
                <ShieldAlert className="h-3 w-3" />
                Redacted ({detail.redactions_count})
              </span>
            )}
            {detail?.redaction_status === "clean" && (
              <span className="inline-flex items-center gap-1 rounded-md border border-[#10B981]/30 bg-[#10B981]/10 px-2 py-0.5 text-[11px] font-medium text-[#10B981]">
                <ShieldCheck className="h-3 w-3" />
                Verified Clean
              </span>
            )}
            {detail?.redaction_status === "quarantined" && (
              <span className="inline-flex items-center gap-1 rounded-md border border-[#EF4444]/40 bg-[#EF4444]/10 px-2 py-0.5 text-[11px] font-medium text-[#EF4444]">
                <Ban className="h-3 w-3" />
                Quarantined
              </span>
            )}
          </div>
          <p className="truncate font-mono text-[11.5px] text-[var(--text-muted)]" title={fullPath}>
            {fullPath}
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
            <RotateCw className="h-3.5 w-3.5" />
            Refresh File
          </Button>
        </div>
      </div>

      {/* Metadata & Redaction Section (kept accessible above scrollable code) */}
      <div className="shrink-0 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] px-4 py-3">
        {detailLoading ? (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {[1, 2, 3, 4].map((idx) => (
              <div key={idx} className="space-y-1.5">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="h-4 w-28" />
              </div>
            ))}
          </div>
        ) : detailError ? (
          <div className="flex flex-col gap-2.5 rounded-lg border border-[#EF4444]/30 bg-[#EF4444]/5 p-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2 text-xs text-[var(--text-primary)]">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#EF4444]" />
              <span>{detailError.message}</span>
            </div>
            {detailError.kind === "snapshot_changed" ? (
              <Button type="button" variant="secondary" size="sm" onClick={onReloadSnapshot}>
                Reload Snapshot
              </Button>
            ) : (
              <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
                Retry
              </Button>
            )}
          </div>
        ) : detail ? (
          <div className="space-y-2.5">
            <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-3">
              <div className="min-w-0">
                <p className="text-[11px] text-[var(--text-muted)]">Original Size</p>
                <p className="mt-0.5 truncate font-medium text-[var(--text-primary)]">
                  {formatFileSize(detail.size_bytes)}
                </p>
              </div>
              <div className="min-w-0">
                <p className="text-[11px] text-[var(--text-muted)]">Sanitized Size</p>
                <p className="mt-0.5 truncate font-medium text-[var(--text-primary)]">
                  {detail.sanitized_size_bytes !== null
                    ? formatFileSize(detail.sanitized_size_bytes)
                    : "Not stored"}
                </p>
              </div>
              <div className="min-w-0">
                <p className="text-[11px] text-[var(--text-muted)]">Retrieval Status</p>
                <p className="mt-0.5 truncate font-medium capitalize text-[var(--text-primary)]">
                  {detail.retrieval_status}
                  {detail.skip_reason ? ` (${detail.skip_reason})` : ""}
                </p>
              </div>
              <div className="min-w-0">
                <p className="text-[11px] text-[var(--text-muted)]">Encoding / Mode</p>
                <p className="mt-0.5 truncate font-mono text-[11.5px] text-[var(--text-primary)]">
                  {detail.encoding || "—"} · {detail.git_mode}
                </p>
              </div>
              <div className="min-w-0">
                <p className="text-[11px] text-[var(--text-muted)]">Detection</p>
                <p className="mt-0.5 truncate font-medium text-[var(--text-primary)]">
                  {cls
                    ? `${cls.detection_method} (${cls.confidence})`
                    : "Unclassified"}
                </p>
              </div>
              <div className="min-w-0">
                <p className="text-[11px] text-[var(--text-muted)]">Sanitized SHA-256</p>
                <p
                  className="mt-0.5 truncate font-mono text-[11.5px] text-[var(--text-body)]"
                  title={detail.sanitized_sha256 || undefined}
                >
                  {detail.sanitized_sha256 ? `${detail.sanitized_sha256.slice(0, 12)}…` : "—"}
                </p>
              </div>
            </div>

            {roleTags.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-[var(--text-muted)]">Roles:</span>
                {roleTags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded border border-[var(--border-default)] bg-[var(--bg-card)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-secondary)]"
                  >
                    {tag}
                  </span>
                ))}
              </div>
            )}

            {(detail.redactions_count > 0 || detail.redaction_findings.length > 0) && (
              <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] p-2.5">
                <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
                    <Lock className="h-3.5 w-3.5 text-[#F59E0B]" />
                    <span>
                      Secret Redaction Summary ({detail.redactions_count} finding
                      {detail.redactions_count === 1 ? "" : "s"})
                    </span>
                  </div>
                  {detail.redaction_findings_truncated && (
                    <span className="text-[11px] text-[var(--text-muted)]">
                      Showing first {detail.redaction_findings.length} of{" "}
                      {detail.redactions_count} findings
                    </span>
                  )}
                </div>

                <div className="flex max-h-20 flex-wrap gap-1.5 overflow-y-auto">
                  {detail.redaction_findings.map((finding, idx) => (
                    <span
                      key={`${finding.category}-${finding.line}-${idx}`}
                      className="inline-flex items-center gap-1.5 rounded border border-[var(--border-default)] bg-[var(--bg-recessed)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-secondary)]"
                    >
                      <span>{finding.category}</span>
                      <span className="text-[var(--text-muted)]">L{finding.line}</span>
                      <span className="text-[var(--text-muted)]">({finding.confidence})</span>
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : null}
      </div>

      {/* Sanitized Content Viewer (independently scrollable) */}
      <div className={`flex min-h-0 flex-1 flex-col ${isPanel ? "p-4" : "p-5"}`}>
        {contentLoading ? (
          <div className="flex-1 space-y-2 rounded-xl border border-[var(--border-default)] bg-[var(--bg-code)] p-4">
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-5/6" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        ) : detail &&
          !detail.has_sanitized_content &&
          !content &&
          (!contentError || contentError.kind === "file_unavailable") ? (
          <div className="overflow-y-auto">
            <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-4 text-xs text-[var(--text-muted)]">
              {describeUnavailableReason(detail)}
            </div>
          </div>
        ) : contentError ? (
          <div className="overflow-y-auto">
            <div className="flex flex-col gap-3 rounded-xl border border-[var(--border-default)] bg-[var(--bg-recessed)] p-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-start gap-2.5">
                <AlertTriangle
                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                    contentError.kind === "rate_limited"
                      ? "text-[#F59E0B]"
                      : "text-[#EF4444]"
                  }`}
                />
                <div className="space-y-1 text-xs">
                  <p className="font-semibold text-[var(--text-primary)]">
                    {contentError.kind === "rate_limited"
                      ? "Content Rate Limit Reached"
                      : contentError.kind === "unsupported_encoding"
                        ? "Unsupported Character Encoding"
                        : contentError.kind === "snapshot_changed"
                          ? "Repository Snapshot Changed"
                          : "Content Preview Unavailable"}
                  </p>
                  <p className="text-[var(--text-muted)]">{contentError.message}</p>
                </div>
              </div>
              {contentError.kind === "snapshot_changed" ? (
                <Button type="button" variant="secondary" size="sm" onClick={onReloadSnapshot}>
                  Reload Snapshot
                </Button>
              ) : contentError.kind === "rate_limited" ||
                contentError.kind === "network" ||
                contentError.kind === "server" ? (
                <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
                  Retry
                </Button>
              ) : null}
            </div>
          </div>
        ) : content ? (
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--bg-code)]">
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] bg-[var(--bg-code-header)] px-3.5 py-2">
              <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-[var(--text-muted)]">
                <span className="uppercase tracking-wider">
                  {content.language || "plain text"}
                </span>
                <span>·</span>
                <span>{formatFileSize(content.returned_bytes)} displayed</span>
                {content.truncated && (
                  <>
                    <span>·</span>
                    <span className="font-medium text-[#F59E0B]">Truncated preview</span>
                  </>
                )}
              </div>
              <button
                type="button"
                onClick={() => void handleCopyCode()}
                disabled={content.content.length === 0}
                className="inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-[11px] text-[var(--text-body)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-strong)] disabled:opacity-40 cursor-pointer"
              >
                {copied ? (
                  <>
                    <Check className="h-3 w-3 text-[#10B981]" />
                    <span>Copied</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    <span>Copy</span>
                  </>
                )}
              </button>
            </div>

            {content.truncated && (
              <div className="shrink-0 border-b border-[var(--border-divider)] bg-[#F59E0B]/10 px-3.5 py-2 text-[11.5px] text-[var(--text-primary)]">
                Showing first {formatFileSize(content.returned_bytes)} of{" "}
                {formatFileSize(content.sanitized_size_bytes ?? content.returned_bytes)} sanitized bytes.
              </div>
            )}

            {content.content.length === 0 ? (
              <div className="flex flex-1 items-center justify-center p-6 text-center text-xs text-[var(--text-muted)]">
                Empty file (0 bytes) — verified clean in active snapshot.
              </div>
            ) : (
              <pre
                className={`min-w-0 overflow-auto p-3.5 font-mono text-[12px] leading-relaxed text-[var(--text-secondary)] ${
                  isPanel
                    ? "min-h-[260px] max-h-[62dvh] flex-1 lg:min-h-0 lg:max-h-none"
                    : "max-h-[520px]"
                }`}
              >
                <code>
                  {lines.map((line, idx) => (
                    <div key={idx} className="flex min-w-0">
                      <span className="mr-4 inline-block w-10 shrink-0 select-none text-right text-[11px] text-[var(--text-muted)]">
                        {idx + 1}
                      </span>
                      <span className="min-w-0 whitespace-pre">
                        {renderTokenizedCodeLine(line) || "\u00A0"}
                      </span>
                    </div>
                  ))}
                </code>
              </pre>
            )}
          </div>
        ) : null}
      </div>
    </>
  );

  if (isPanel) {
    return (
      <div
        className="flex h-full min-h-0 min-w-0 flex-col bg-[var(--bg-card)]"
        data-testid="file-preview-panel-content"
      >
        {viewerInner}
      </div>
    );
  }

  return <Card className="overflow-hidden">{viewerInner}</Card>;
}
