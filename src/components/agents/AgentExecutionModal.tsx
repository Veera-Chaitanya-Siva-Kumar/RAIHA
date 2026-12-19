"use client";

import React from "react";
import { AlertTriangle, CheckCircle2, Clock, FileText, Terminal, XCircle } from "lucide-react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import type { ApiAgentExecution } from "@/lib/api/types";

interface AgentExecutionModalProps {
  execution: ApiAgentExecution | null;
  onClose: () => void;
  onCancelExecution?: (executionId: string) => Promise<void>;
}

export function ExecutionStatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    completed: "border-emerald-500/40 bg-emerald-500/10 text-emerald-400",
    failed: "border-red-500/40 bg-red-500/10 text-red-400",
    cancelled: "border-amber-500/40 bg-amber-500/10 text-amber-400",
    running: "border-sky-500/40 bg-sky-500/10 text-sky-400",
  };
  const label = status.charAt(0).toUpperCase() + status.slice(1);
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
        styles[status] ?? "border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-secondary)]"
      }`}
    >
      {status === "completed" && <CheckCircle2 className="h-3 w-3" />}
      {status === "failed" && <XCircle className="h-3 w-3" />}
      {status === "cancelled" && <AlertTriangle className="h-3 w-3" />}
      {status === "running" && <Clock className="h-3 w-3 animate-spin" />}
      {label}
    </span>
  );
}

export function AgentExecutionModal({
  execution,
  onClose,
  onCancelExecution,
}: AgentExecutionModalProps) {
  return (
    <Modal
      open={Boolean(execution)}
      onClose={onClose}
      title={execution ? `${execution.agent_name} — Execution Detail` : "Execution Detail"}
      subtitle={
        execution
          ? `${execution.provider ?? "Default Provider"} • ${execution.logical_model ?? execution.model ?? "Default Model"}`
          : undefined
      }
      maxWidthClass="max-w-3xl"
    >
      {execution && (
        <div className="space-y-4 max-h-[76vh] overflow-y-auto pr-1">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3">
            <div className="flex flex-wrap items-center gap-2">
              <ExecutionStatusBadge status={execution.status} />
              <TypeBadge label={execution.agent_type} />
              {execution.used_rag && (
                <TypeBadge label={`RAG: ${execution.grounding_status ?? "active"}`} />
              )}
            </div>
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-muted)]">
              {execution.latency_ms != null && (
                <span>Latency: {Math.round(execution.latency_ms)} ms</span>
              )}
              {execution.token_usage?.total_tokens != null && (
                <span>Tokens: {execution.token_usage.total_tokens}</span>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-2 text-[11px] text-[var(--text-muted)] sm:grid-cols-2">
            <div className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2">
              <span className="block font-medium text-[var(--text-secondary)]">Started At</span>
              <span>{new Date(execution.started_at).toLocaleString()}</span>
            </div>
            <div className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2">
              <span className="block font-medium text-[var(--text-secondary)]">Completed At</span>
              <span>
                {execution.completed_at
                  ? new Date(execution.completed_at).toLocaleString()
                  : "In progress"}
              </span>
            </div>
          </div>

          <div>
            <h3 className="mb-1.5 text-xs font-semibold text-[var(--text-secondary)]">
              Task Input
            </h3>
            <div className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3 text-xs text-[var(--text-primary)] whitespace-pre-wrap break-words">
              {execution.task_input}
            </div>
          </div>

          {execution.tool_trace.length > 0 && (
            <div>
              <h3 className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-[var(--text-secondary)]">
                <Terminal className="h-3.5 w-3.5" />
                Tool Execution Trace
              </h3>
              <div className="space-y-1.5">
                {execution.tool_trace.map((item, idx) => (
                  <div
                    key={`${item.tool}-${idx}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs"
                  >
                    <span className="font-medium text-[var(--text-primary)]">
                      {item.tool}
                    </span>
                    <span className="text-[11px] text-[var(--text-muted)]">
                      [{item.status}] {item.detail}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {execution.error_message && (
            <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-400">
              <p className="font-semibold">
                {execution.error_code ?? "EXECUTION_ERROR"}
              </p>
              <p className="mt-1">{execution.error_message}</p>
            </div>
          )}

          {execution.output_text && (
            <div>
              <h3 className="mb-1.5 text-xs font-semibold text-[var(--text-secondary)]">
                Agent Output
              </h3>
              <div className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] p-4">
                <MarkdownRenderer content={execution.output_text} />
              </div>
            </div>
          )}

          {execution.citations.length > 0 && (
            <div>
              <h3 className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-[var(--text-secondary)]">
                <FileText className="h-3.5 w-3.5" />
                Verified Citations ({execution.citations.length})
              </h3>
              <div className="space-y-1.5">
                {execution.citations.map((cit, idx) => (
                  <div
                    key={`${cit.chunk_id}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] px-3 py-2 text-xs"
                  >
                    <span className="font-medium text-[var(--text-primary)] truncate">
                      [{cit.citation_id}] {cit.document_name}
                    </span>
                    <span className="text-[11px] text-[var(--text-muted)] shrink-0">
                      Chunk {cit.chunk_index} • Score {cit.similarity_score.toFixed(2)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-[var(--border-divider)] pt-3">
            {execution.status === "running" && onCancelExecution && (
              <Button
                type="button"
                variant="danger"
                size="sm"
                onClick={() => onCancelExecution(execution.id)}
              >
                Cancel Execution
              </Button>
            )}
            <Button type="button" variant="secondary" size="sm" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}
