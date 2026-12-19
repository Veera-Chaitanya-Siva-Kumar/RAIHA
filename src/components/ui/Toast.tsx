"use client";

import React from "react";
import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import type { ToastMessage } from "@/types";

interface ToastContainerProps {
  toasts: ToastMessage[];
  onDismiss: (id: string) => void;
}

export function ToastContainer({ toasts, onDismiss }: ToastContainerProps) {
  if (toasts.length === 0) return null;

  return (
    <div className="fixed bottom-5 right-5 z-[60] flex w-full max-w-sm flex-col gap-2.5 px-4 sm:px-0">
      {toasts.map((toast) => {
        const icon =
          toast.variant === "success" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0 text-[#10B981]" />
          ) : toast.variant === "error" ? (
            <AlertCircle className="h-4 w-4 shrink-0 text-[#EF4444]" />
          ) : toast.variant === "warning" ? (
            <AlertCircle className="h-4 w-4 shrink-0 text-[#F59E0B]" />
          ) : (
            <Info className="h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
          );

        return (
          <div
            key={toast.id}
            role="status"
            data-toast-item
            className="cosmic-card cosmic-modal-enter relative flex items-start gap-3 overflow-hidden rounded-xl border border-[var(--cosmic-rim-hover)] p-3.5 backdrop-blur-xl"
          >
            <span
              aria-hidden="true"
              className="cosmic-specular-edge pointer-events-none absolute inset-x-4 top-0 h-px opacity-75"
            />
            <div className="mt-0.5">{icon}</div>
            <div className="flex-1 min-w-0">
              <p className="text-[13px] font-medium text-[var(--text-primary)]">{toast.title}</p>
              {toast.description && (
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">{toast.description}</p>
              )}
            </div>
            <button
              type="button"
              onClick={() => onDismiss(toast.id)}
              aria-label="Dismiss notification"
              className="rounded p-1 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
