"use client";

import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, Check } from "lucide-react";

export interface DropdownOption {
  label: string;
  value: string;
}

interface DropdownProps {
  options: DropdownOption[];
  value: string;
  onChange: (value: string) => void;
  prefixLabel?: string;
  className?: string;
  size?: "sm" | "md";
}

export function Dropdown({
  options,
  value,
  onChange,
  prefixLabel,
  className = "",
  size = "md",
}: DropdownProps) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleOutside(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleKey);
    };
  }, []);

  const selected = options.find((o) => o.value === value) ?? options[0];

  return (
    <div ref={containerRef} className={`relative inline-block ${className}`}>
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={() => setOpen((prev) => !prev)}
        className={`flex w-full items-center justify-between gap-2.5 rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] text-[var(--text-primary)] backdrop-blur-sm transition-all duration-150 hover:border-[var(--cosmic-rim-hover)] hover:bg-[var(--bg-surface)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-pointer ${
          size === "sm" ? "h-8 px-3 text-xs" : "h-10 px-3.5 text-[13px]"
        }`}
      >
        <span className="truncate">
          {prefixLabel ? <span className="text-[var(--text-muted)]">{prefixLabel} </span> : null}
          <span>{selected?.label}</span>
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
            open ? "rotate-180" : ""
          }`}
        />
      </button>

      {open && (
        <div
          role="listbox"
          className="cosmic-card cosmic-modal-enter absolute right-0 z-40 mt-1.5 min-w-[170px] w-full rounded-[10px] border p-1 backdrop-blur-md"
        >
          {options.map((opt) => {
            const active = opt.value === value;
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={active}
                onClick={() => {
                  onChange(opt.value);
                  setOpen(false);
                }}
                className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-[12.5px] transition-colors cursor-pointer ${
                  active
                    ? "bg-[var(--bg-surface)] text-[var(--text-strong)] font-medium"
                    : "text-[var(--text-body)] hover:bg-[var(--bg-surface)]/80 hover:text-[var(--text-primary)]"
                }`}
              >
                <span className="truncate">{opt.label}</span>
                {active && <Check className="h-3.5 w-3.5 text-[var(--text-strong)]" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
