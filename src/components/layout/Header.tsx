"use client";

import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Bell, CheckCheck, LogOut, Menu, Moon, Search, SunMedium } from "lucide-react";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { capitalizeRole, getInitials } from "@/utils/format";

export function Header() {
  const router = useRouter();
  const { user, logout } = useAuth();
  const {
    notifications,
    unreadNotificationsCount,
    markAllNotificationsRead,
    theme,
    toggleTheme,
    setGlobalSearchOpen,
    setIsMobileSidebarOpen,
    addToast,
  } = useApp();

  const [notifOpen, setNotifOpen] = useState(false);
  const [avatarOpen, setAvatarOpen] = useState(false);
  const notifRef = useRef<HTMLDivElement>(null);
  const avatarRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleOutside(e: MouseEvent) {
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) {
        setNotifOpen(false);
      }
      if (avatarRef.current && !avatarRef.current.contains(e.target as Node)) {
        setAvatarOpen(false);
      }
    }
    function handleEscape(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setNotifOpen(false);
        setAvatarOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleEscape);
    };
  }, []);

  const initials = getInitials(user?.full_name);

  async function handleLogout() {
    setAvatarOpen(false);
    await logout();
    addToast({ title: "Signed out of RAIHA", variant: "default" });
    router.replace("/login");
  }

  return (
    <header className="sticky top-0 z-30 flex h-[66px] w-full items-center justify-between gap-4 border-b border-[var(--cosmic-rim-border)] bg-[var(--bg-header)] px-4 sm:px-7 backdrop-blur-md">
      <div className="flex flex-1 items-center gap-3 min-w-0">
        <button
          type="button"
          onClick={() => setIsMobileSidebarOpen(true)}
          aria-label="Open navigation menu"
          className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] text-[var(--text-secondary)] transition-colors hover:border-[var(--cosmic-rim-hover)] hover:bg-[var(--bg-surface)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] lg:hidden cursor-pointer"
        >
          <Menu className="h-4 w-4" />
        </button>

        <button
          type="button"
          onClick={() => setGlobalSearchOpen(true)}
          className="group relative flex h-10 w-full min-w-0 max-w-[480px] items-center justify-between gap-3 overflow-hidden rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3.5 text-left backdrop-blur-sm transition-all duration-150 hover:border-[var(--cosmic-rim-hover)] hover:shadow-[var(--cosmic-glow-soft)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-text"
        >
          <span
            aria-hidden="true"
            className="cosmic-specular-edge pointer-events-none absolute inset-x-4 top-0 h-px opacity-50 transition-opacity group-hover:opacity-90"
          />
          <span className="flex items-center gap-2.5 min-w-0">
            <Search className="h-4 w-4 shrink-0 text-[var(--text-muted)] transition-colors group-hover:text-[var(--text-primary)]" />
            <span className="truncate text-[13px] text-[var(--text-muted)] group-hover:text-[var(--text-body)]">
              Search documents, projects, or ask RAIHA...
            </span>
          </span>
          <kbd className="hidden sm:inline-flex items-center rounded-md border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]/90 px-2 py-0.5 font-mono text-[10px] font-medium text-[var(--text-secondary)]">
            Ctrl K
          </kbd>
        </button>
      </div>

      <div className="flex items-center gap-2 sm:gap-2.5">
        <div ref={notifRef} className="relative">
          <button
            type="button"
            onClick={() => setNotifOpen((prev) => !prev)}
            aria-label="Notifications"
            aria-expanded={notifOpen}
            className="relative flex h-9 w-9 items-center justify-center rounded-full border border-transparent text-[var(--text-secondary)] transition-all duration-150 hover:border-[var(--cosmic-rim-border)] hover:bg-[var(--cosmic-glass-bg)] hover:text-[var(--text-primary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-pointer"
          >
            <Bell className="h-[17px] w-[17px]" strokeWidth={1.8} />
            {unreadNotificationsCount > 0 && (
              <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-[var(--text-strong)] shadow-[0_0_8px_rgba(255,255,255,0.85)]" />
            )}
          </button>

          {notifOpen && (
            <div className="cosmic-card cosmic-modal-enter absolute right-0 mt-2 w-80 overflow-hidden rounded-xl border border-[var(--cosmic-rim-hover)] p-3 backdrop-blur-xl">
              <span
                aria-hidden="true"
                className="cosmic-specular-edge pointer-events-none absolute inset-x-6 top-0 h-px opacity-75"
              />
              <div className="mb-2.5 flex items-center justify-between border-b border-[var(--border-divider)] pb-2">
                <span className="text-xs font-semibold text-[var(--text-strong)]">
                  Notifications
                </span>
                {notifications.length > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      markAllNotificationsRead();
                      addToast({
                        title: "All notifications marked as read",
                        variant: "default",
                      });
                    }}
                    className="inline-flex items-center gap-1 text-[11px] text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <CheckCheck className="h-3.5 w-3.5" />
                    Mark all read
                  </button>
                )}
              </div>
              <div className="space-y-2 max-h-64 overflow-y-auto">
                {notifications.length === 0 ? (
                  <p className="py-5 text-center text-xs text-[var(--text-muted)]">
                    No new session notifications.
                  </p>
                ) : (
                  notifications.map((n) => (
                    <div
                      key={n.id}
                      className={`rounded-lg border p-2.5 transition-colors ${
                        n.read
                          ? "border-transparent bg-[var(--bg-recessed)]"
                          : "border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]/80"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="text-xs font-medium text-[var(--text-primary)]">
                          {n.title}
                        </p>
                        <span className="shrink-0 text-[10px] text-[var(--text-muted)]">
                          {n.time}
                        </span>
                      </div>
                      {n.description ? (
                        <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                          {n.description}
                        </p>
                      ) : null}
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={toggleTheme}
          data-theme-mode={theme}
          aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          className="flex h-9 w-9 items-center justify-center rounded-full border border-transparent text-[var(--text-secondary)] transition-all duration-150 hover:border-[var(--cosmic-rim-border)] hover:bg-[var(--cosmic-glass-bg)] hover:text-[var(--text-primary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-pointer"
        >
          {theme === "dark" ? (
            <SunMedium className="h-[17px] w-[17px]" strokeWidth={1.8} />
          ) : (
            <Moon className="h-[17px] w-[17px]" strokeWidth={1.8} />
          )}
        </button>

        <div ref={avatarRef} className="relative">
          <button
            type="button"
            onClick={() => setAvatarOpen((prev) => !prev)}
            aria-label="Account menu"
            aria-expanded={avatarOpen}
            className="flex h-9 w-9 items-center justify-center rounded-full border border-[var(--cosmic-rim-hover)] bg-[var(--bg-surface)] text-xs font-semibold text-[var(--text-strong)] shadow-[var(--cosmic-glow-soft)] transition-all duration-150 hover:border-[var(--cosmic-rim-active)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-pointer"
          >
            {initials}
          </button>

          {avatarOpen && (
            <div className="cosmic-card cosmic-modal-enter absolute right-0 mt-2 w-60 overflow-hidden rounded-xl border border-[var(--cosmic-rim-hover)] p-2 backdrop-blur-xl">
              <span
                aria-hidden="true"
                className="cosmic-specular-edge pointer-events-none absolute inset-x-6 top-0 h-px opacity-75"
              />
              <div className="border-b border-[var(--border-divider)] px-2.5 py-2">
                <p className="truncate text-xs font-semibold text-[var(--text-strong)]">
                  {user?.full_name ?? "User"}
                </p>
                <p className="truncate text-[11px] text-[var(--text-muted)]">
                  {user?.email ?? ""} • {capitalizeRole(user?.role)}
                </p>
              </div>
              <div className="mt-1 space-y-0.5">
                <button
                  type="button"
                  onClick={() => {
                    setAvatarOpen(false);
                    router.push("/documents");
                  }}
                  className="w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--text-body)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  Manage Documents
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAvatarOpen(false);
                    router.push("/projects");
                  }}
                  className="w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--text-body)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  Manage Projects
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAvatarOpen(false);
                    router.push("/settings");
                  }}
                  className="w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--text-body)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  Workspace Settings
                </button>
                <div className="my-1 border-t border-[var(--border-divider)]" />
                <button
                  type="button"
                  onClick={() => void handleLogout()}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-[#EF4444] transition-colors hover:bg-[#EF4444]/10 cursor-pointer"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  <span>Sign Out</span>
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
