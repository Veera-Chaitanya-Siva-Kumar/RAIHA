"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BarChart2,
  Database,
  FileText,
  Folder,
  Keyboard,
  LayoutGrid,
  LogOut,
  MessageSquareText,
  MoreHorizontal,
  Settings,
  User,
  Users,
  Waypoints,
  X,
} from "lucide-react";
import { CosmicStarFlare } from "@/components/brand/CosmicBackdrop";
import { RaihaWordmark } from "@/components/brand/RaihaWordmark";
import { GitHubMarkIcon } from "@/components/ui/GitHubMarkIcon";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { SIDEBAR_NAV_ITEMS, type NavItem } from "@/data/navigation";
import { capitalizeRole, getInitials } from "@/utils/format";

const NAV_GROUPS: Array<{ label: string; ids: string[] }> = [
  { label: "Core", ids: ["dashboard", "ai-chat", "documents", "knowledge-base"] },
  { label: "Intelligence", ids: ["agents", "github-analysis", "projects", "reports"] },
  { label: "Workspace", ids: ["team", "settings"] },
];

function NavIcon({ icon, active }: { icon: NavItem["icon"]; active: boolean }) {
  const cls = `h-[17px] w-[17px] shrink-0 transition-all duration-150 ${
    active
      ? "text-[var(--nav-active-text)]"
      : "text-[var(--text-muted)] group-hover:text-[var(--text-primary)]"
  }`;

  switch (icon) {
    case "dashboard":
      return <LayoutGrid className={cls} strokeWidth={1.85} />;
    case "chat":
      return <MessageSquareText className={cls} strokeWidth={1.85} />;
    case "documents":
      return <FileText className={cls} strokeWidth={1.85} />;
    case "knowledge":
      return <Database className={cls} strokeWidth={1.85} />;
    case "agents":
      return <Waypoints className={cls} strokeWidth={1.85} />;
    case "github":
      return <GitHubMarkIcon className={cls} />;
    case "projects":
      return <Folder className={cls} strokeWidth={1.85} />;
    case "reports":
      return <BarChart2 className={cls} strokeWidth={1.85} />;
    case "team":
      return <Users className={cls} strokeWidth={1.85} />;
    case "settings":
      return <Settings className={cls} strokeWidth={1.85} />;
  }
}

export function Sidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const { user, logout } = useAuth();
  const {
    isMobileSidebarOpen,
    setIsMobileSidebarOpen,
    setGlobalSearchOpen,
    addToast,
  } = useApp();
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onOutside(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setProfileMenuOpen(false);
      }
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setProfileMenuOpen(false);
        setIsMobileSidebarOpen(false);
      }
    }
    document.addEventListener("mousedown", onOutside);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onOutside);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [setIsMobileSidebarOpen]);

  const displayName = user?.full_name ?? "Account";
  const displayRole = capitalizeRole(user?.role);
  const initials = getInitials(user?.full_name);

  async function handleSignOut() {
    setProfileMenuOpen(false);
    setIsMobileSidebarOpen(false);
    await logout();
    addToast({ title: "Signed out of RAIHA", variant: "default" });
    router.replace("/login");
  }

  const itemMap = new Map(SIDEBAR_NAV_ITEMS.map((item) => [item.id, item]));

  const sidebarContent = (
    <aside className="relative flex h-full w-[264px] shrink-0 flex-col border-r border-[var(--cosmic-rim-border)] bg-[var(--bg-sidebar)] select-none">
      {/* Subtle top specular illumination along rail edge */}
      <span
        aria-hidden="true"
        className="cosmic-specular-edge pointer-events-none absolute inset-x-5 top-0 h-px opacity-75"
      />

      {/* Brand Header */}
      <div className="flex items-start justify-between px-5 pt-5 pb-4">
        <Link
          href="/"
          onClick={() => setIsMobileSidebarOpen(false)}
          className="group block rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)]"
        >
          <div className="flex items-center gap-2">
            <RaihaWordmark size="sm" />
            <CosmicStarFlare className="h-2.5 w-2.5 text-[var(--text-secondary)] opacity-75 transition-transform duration-300 group-hover:scale-125 group-hover:opacity-100" />
          </div>
          <p className="mt-1.5 text-[11px] font-normal tracking-[0.02em] text-[var(--text-muted)]">
            The Arcane Intelligence Core
          </p>
        </Link>

        <button
          type="button"
          onClick={() => setIsMobileSidebarOpen(false)}
          aria-label="Close navigation menu"
          className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] lg:hidden cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Grouped Navigation List */}
      <nav
        aria-label="Primary Navigation"
        className="flex-1 overflow-y-auto px-3 py-1 space-y-4"
      >
        {NAV_GROUPS.map((group) => {
          const items = group.ids
            .map((id) => itemMap.get(id))
            .filter((item): item is NavItem => Boolean(item));
          if (items.length === 0) return null;

          return (
            <div key={group.label} className="space-y-1">
              <p className="px-3 pb-0.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--text-muted)]/80">
                {group.label}
              </p>
              {items.map((item) => {
                const isActive =
                  item.href === "/"
                    ? pathname === "/"
                    : pathname.startsWith(item.href);

                return (
                  <Link
                    key={item.id}
                    href={item.href}
                    aria-current={isActive ? "page" : undefined}
                    onClick={() => setIsMobileSidebarOpen(false)}
                    className={`group relative flex items-center gap-3 rounded-[10px] px-3 py-2 text-[13px] transition-all duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] ${
                      isActive
                        ? "bg-[var(--nav-active-bg)] text-[var(--nav-active-text)] font-semibold shadow-[var(--cosmic-btn-glow)]"
                        : "border border-transparent text-[var(--text-body)] font-medium hover:border-[var(--cosmic-rim-border)] hover:bg-[var(--bg-surface)]/75 hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <NavIcon icon={item.icon} active={isActive} />
                    <span className="truncate">{item.label}</span>
                  </Link>
                );
              })}
            </div>
          );
        })}
      </nav>

      {/* Bottom User Profile Card */}
      <div ref={menuRef} className="relative p-3 pt-2">
        {profileMenuOpen && (
          <div className="cosmic-card cosmic-modal-enter absolute bottom-[72px] left-3 right-3 z-40 rounded-xl border border-[var(--cosmic-rim-hover)] p-1.5 backdrop-blur-xl">
            <button
              type="button"
              onClick={() => {
                setProfileMenuOpen(false);
                router.push("/settings");
                setIsMobileSidebarOpen(false);
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[var(--text-secondary)] transition-colors hover:bg-[var(--bg-surface)] cursor-pointer"
            >
              <User className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              <span>Profile &amp; Settings</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setProfileMenuOpen(false);
                setGlobalSearchOpen(true);
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[var(--text-secondary)] transition-colors hover:bg-[var(--bg-surface)] cursor-pointer"
            >
              <Keyboard className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              <span>Command Search (Ctrl+K)</span>
            </button>
            <div className="my-1 border-t border-[var(--border-divider)]" />
            <button
              type="button"
              onClick={() => void handleSignOut()}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[#EF4444] transition-colors hover:bg-[#EF4444]/10 cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign Out</span>
            </button>
          </div>
        )}

        <div className="cosmic-card flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] px-3 py-2.5 transition-colors hover:border-[var(--cosmic-rim-hover)]">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-hover)] bg-[var(--text-primary)] text-[11px] font-bold text-[var(--bg-main)] shadow-[var(--cosmic-glow-soft)]">
              {initials}
            </div>
            <div className="min-w-0">
              <p className="truncate text-[12.5px] font-medium text-[var(--text-primary)]">
                {displayName}
              </p>
              <p className="truncate text-[10.5px] text-[var(--text-muted)]">
                {displayRole}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setProfileMenuOpen((prev) => !prev)}
            aria-label="User profile options"
            aria-expanded={profileMenuOpen}
            className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] cursor-pointer"
          >
            <MoreHorizontal className="h-4 w-4" />
          </button>
        </div>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden lg:block lg:h-screen lg:sticky lg:top-0">
        {sidebarContent}
      </div>

      {isMobileSidebarOpen && (
        <div
          className="fixed inset-0 z-50 flex lg:hidden bg-black/75 backdrop-blur-[3px]"
          onClick={() => setIsMobileSidebarOpen(false)}
        >
          <div className="h-full" onClick={(e) => e.stopPropagation()}>
            {sidebarContent}
          </div>
        </div>
      )}
    </>
  );
}
