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
            <Info className="h-4 w-4 shrink-0 text-[#D8DDE2]" />
          );

        return (
          <div
            key={toast.id}
            className="flex items-start gap-3 rounded-xl border border-[#252A30] bg-[#101316] p-3.5 shadow-2xl"
          >
            <div className="mt-0.5">{icon}</div>
            <div className="flex-1 min-w-0">
              <p className="text-[13px] font-medium text-[#F5F5F5]">{toast.title}</p>
              {toast.description && (
                <p className="mt-0.5 text-xs text-[#858D96]">{toast.description}</p>
              )}
            </div>
            <button
              type="button"
              onClick={() => onDismiss(toast.id)}
              aria-label="Dismiss notification"
              className="rounded p-1 text-[#858D96] transition-colors hover:bg-[#15191D] hover:text-[#F5F5F5] cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
