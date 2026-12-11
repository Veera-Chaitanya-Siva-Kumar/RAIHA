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
import { RaihaWordmark } from "@/components/brand/RaihaWordmark";
import { GitHubMarkIcon } from "@/components/ui/GitHubMarkIcon";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { SIDEBAR_NAV_ITEMS, type NavItem } from "@/data/navigation";
import { capitalizeRole, getInitials } from "@/utils/format";

function NavIcon({ icon, active }: { icon: NavItem["icon"]; active: boolean }) {
  const cls = `h-[18px] w-[18px] shrink-0 transition-colors ${
    active
      ? "text-[var(--nav-active-text)]"
      : "text-[var(--text-body)] group-hover:text-[var(--text-primary)]"
  }`;

  switch (icon) {
    case "dashboard":
      return <LayoutGrid className={cls} strokeWidth={1.8} />;
    case "chat":
      return <MessageSquareText className={cls} strokeWidth={1.8} />;
    case "documents":
      return <FileText className={cls} strokeWidth={1.8} />;
    case "knowledge":
      return <Database className={cls} strokeWidth={1.8} />;
    case "agents":
      return <Waypoints className={cls} strokeWidth={1.8} />;
    case "github":
      return <GitHubMarkIcon className={cls} />;
    case "projects":
      return <Folder className={cls} strokeWidth={1.8} />;
    case "reports":
      return <BarChart2 className={cls} strokeWidth={1.8} />;
    case "team":
      return <Users className={cls} strokeWidth={1.8} />;
    case "settings":
      return <Settings className={cls} strokeWidth={1.8} />;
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
    document.addEventListener("mousedown", onOutside);
    return () => document.removeEventListener("mousedown", onOutside);
  }, []);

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

  const sidebarContent = (
    <aside className="flex h-full w-[268px] shrink-0 flex-col border-r border-[var(--border-divider)] bg-[var(--bg-sidebar)] select-none">
      {/* Brand Header */}
      <div className="flex items-start justify-between px-5 pt-6 pb-5">
        <Link
          href="/"
          onClick={() => setIsMobileSidebarOpen(false)}
          className="group block focus:outline-none"
        >
          <RaihaWordmark size="sm" />
          <p className="mt-1.5 text-[11.5px] font-normal tracking-[0.01em] text-[var(--text-body)]">
            The Arcane Intelligence Core
          </p>
        </Link>

        <button
          type="button"
          onClick={() => setIsMobileSidebarOpen(false)}
          aria-label="Close navigation menu"
          className="rounded-lg p-1 text-[var(--text-muted)] hover:bg-[var(--bg-card)] hover:text-[var(--text-primary)] lg:hidden cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Navigation List */}
      <nav
        aria-label="Primary Navigation"
        className="flex-1 overflow-y-auto px-3.5 py-1 space-y-1"
      >
        {SIDEBAR_NAV_ITEMS.map((item) => {
          const isActive =
            item.href === "/"
              ? pathname === "/"
              : pathname.startsWith(item.href);

          return (
            <Link
              key={item.id}
              href={item.href}
              onClick={() => setIsMobileSidebarOpen(false)}
              className={`group flex items-center gap-3.5 rounded-[10px] px-3.5 py-2.5 text-[13.5px] transition-all duration-150 ${
                isActive
                  ? "bg-[var(--nav-active-bg)] text-[var(--nav-active-text)] font-semibold shadow-sm"
                  : "text-[var(--text-body)] font-medium hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)]"
              }`}
            >
              <NavIcon icon={item.icon} active={isActive} />
              <span className="truncate">{item.label}</span>
            </Link>
          );
        })}
      </nav>

      {/* Bottom User Profile Card */}
      <div ref={menuRef} className="relative p-3.5 pt-2">
        {profileMenuOpen && (
          <div className="absolute bottom-[74px] left-3.5 right-3.5 z-40 rounded-xl border border-[var(--border-default)] bg-[var(--bg-card)] p-1.5 shadow-2xl">
            <button
              type="button"
              onClick={() => {
                setProfileMenuOpen(false);
                router.push("/settings");
                setIsMobileSidebarOpen(false);
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] cursor-pointer"
            >
              <User className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              <span>Profile & Settings</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setProfileMenuOpen(false);
                setGlobalSearchOpen(true);
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] cursor-pointer"
            >
              <Keyboard className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              <span>Command Search (Ctrl+K)</span>
            </button>
            <div className="my-1 border-t border-[var(--border-divider)]" />
            <button
              type="button"
              onClick={() => void handleSignOut()}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[#EF4444] hover:bg-[#EF4444]/10 cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign Out</span>
            </button>
          </div>
        )}

        <div className="flex items-center justify-between rounded-xl border border-[var(--border-divider)] bg-[var(--bg-sidebar-card)] px-3 py-2.5">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--text-primary)] text-xs font-bold text-[var(--bg-main)]">
              {initials}
            </div>
            <div className="min-w-0">
              <p className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                {displayName}
              </p>
              <p className="truncate text-[11px] text-[var(--text-muted)]">
                {displayRole}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setProfileMenuOpen((prev) => !prev)}
            aria-label="User profile options"
            className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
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
          className="fixed inset-0 z-50 flex lg:hidden bg-black/75 backdrop-blur-[2px]"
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
