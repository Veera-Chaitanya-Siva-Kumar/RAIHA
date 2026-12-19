"use client";

import React, { useRef } from "react";

export interface CosmicTabItem<T extends string = string> {
  id: T;
  label: string;
  icon?: React.ReactNode;
  badge?: string | number;
}

interface CosmicTabsProps<T extends string = string> {
  items: CosmicTabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  ariaLabel: string;
  rightSlot?: React.ReactNode;
  className?: string;
}

export function CosmicTabs<T extends string = string>({
  items,
  value,
  onChange,
  ariaLabel,
  rightSlot,
  className = "",
}: CosmicTabsProps<T>) {
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  function handleKeyDown(index: number, e: React.KeyboardEvent<HTMLButtonElement>) {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft" && e.key !== "Home" && e.key !== "End") {
      return;
    }
    e.preventDefault();
    let nextIndex = index;
    if (e.key === "ArrowRight") nextIndex = (index + 1) % items.length;
    else if (e.key === "ArrowLeft") nextIndex = (index - 1 + items.length) % items.length;
    else if (e.key === "Home") nextIndex = 0;
    else if (e.key === "End") nextIndex = items.length - 1;
    const nextItem = items[nextIndex];
    if (nextItem) {
      onChange(nextItem.id);
      tabRefs.current[nextIndex]?.focus();
    }
  }

  return (
    <div
      className={`cosmic-card relative flex flex-wrap items-center justify-between gap-2.5 rounded-xl border px-2.5 py-2 backdrop-blur-md ${className}`}
    >
      <span
        aria-hidden="true"
        className="cosmic-specular-edge pointer-events-none absolute inset-x-8 top-0 h-px opacity-70"
      />
      <div
        role="tablist"
        aria-label={ariaLabel}
        className="flex flex-wrap items-center gap-1"
      >
        {items.map((item, idx) => {
          const active = item.id === value;
          return (
            <button
              key={item.id}
              ref={(el) => {
                tabRefs.current[idx] = el;
              }}
              type="button"
              role="tab"
              aria-selected={active}
              tabIndex={active ? 0 : -1}
              onClick={() => onChange(item.id)}
              onKeyDown={(e) => handleKeyDown(idx, e)}
              className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-[12px] font-medium transition-all duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-pointer ${
                active
                  ? "border border-[var(--cosmic-rim-active)] bg-[var(--bg-surface)] text-[var(--text-strong)] shadow-[var(--cosmic-glow-soft)]"
                  : "border border-transparent text-[var(--text-muted)] hover:bg-[var(--bg-hover)]/75 hover:text-[var(--text-primary)]"
              }`}
            >
              {item.icon ? <span className="shrink-0">{item.icon}</span> : null}
              <span>{item.label}</span>
              {item.badge !== undefined && (
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium tabular-nums ${
                    active
                      ? "bg-[var(--text-primary)]/12 text-[var(--text-strong)]"
                      : "bg-[var(--bg-surface)] text-[var(--text-muted)]"
                  }`}
                >
                  {item.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>
      {rightSlot ? <div className="flex items-center gap-2">{rightSlot}</div> : null}
    </div>
  );
}
