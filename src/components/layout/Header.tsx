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
    surfaceContrast,
    toggleSurfaceContrast,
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
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, []);

  const initials = getInitials(user?.full_name);

  async function handleLogout() {
    setAvatarOpen(false);
    await logout();
    addToast({ title: "Signed out of RAIHA", variant: "default" });
    router.replace("/login");
  }

  return (
    <header className="sticky top-0 z-30 flex h-[68px] w-full items-center justify-between gap-4 border-b border-[#1D2227]/70 bg-[#080A0C]/95 px-4 sm:px-7 backdrop-blur-sm">
      <div className="flex flex-1 items-center gap-3 min-w-0">
        <button
          type="button"
          onClick={() => setIsMobileSidebarOpen(true)}
          aria-label="Open navigation menu"
          className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] border border-[#252A30] bg-[#101316] text-[#D8DDE2] hover:bg-[#15191D] lg:hidden cursor-pointer"
        >
          <Menu className="h-4 w-4" />
        </button>

        <button
          type="button"
          onClick={() => setGlobalSearchOpen(true)}
          className="group flex h-10 w-full min-w-0 max-w-[460px] items-center justify-between gap-3 overflow-hidden rounded-[10px] border border-[#252A30] bg-[#101316] px-3.5 text-left transition-colors hover:border-[#363D45] cursor-text"
        >
          <span className="flex items-center gap-2.5 min-w-0">
            <Search className="h-4 w-4 shrink-0 text-[#858D96] group-hover:text-[#B7BDC4]" />
            <span className="truncate text-[13px] text-[#858D96]">
              Search documents, projects, or ask RAIHA...
            </span>
          </span>
          <kbd className="hidden sm:inline-flex items-center rounded border border-[#252A30] bg-[#15191D] px-1.5 py-0.5 font-mono text-[10px] text-[#858D96]">
            Ctrl K
          </kbd>
        </button>
      </div>

      <div className="flex items-center gap-2.5 sm:gap-3.5">
        <div ref={notifRef} className="relative">
          <button
            type="button"
            onClick={() => setNotifOpen((prev) => !prev)}
            aria-label="Notifications"
            className="relative flex h-9 w-9 items-center justify-center rounded-full border border-transparent text-[#D8DDE2] transition-colors hover:border-[#252A30] hover:bg-[#101316] cursor-pointer"
          >
            <Bell className="h-[18px] w-[18px]" strokeWidth={1.8} />
            {unreadNotificationsCount > 0 && (
              <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-[#FFFFFF]" />
            )}
          </button>

          {notifOpen && (
            <div className="absolute right-0 mt-2 w-80 rounded-xl border border-[#252A30] bg-[#101316] p-3 shadow-2xl">
              <div className="mb-2.5 flex items-center justify-between border-b border-[#1D2227] pb-2">
                <span className="text-xs font-semibold text-[#F5F5F5]">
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
                    className="inline-flex items-center gap-1 text-[11px] text-[#858D96] hover:text-[#F5F5F5] cursor-pointer"
                  >
                    <CheckCheck className="h-3.5 w-3.5" />
                    Mark all read
                  </button>
                )}
              </div>
              <div className="space-y-2 max-h-64 overflow-y-auto">
                {notifications.length === 0 ? (
                  <p className="py-4 text-center text-xs text-[#858D96]">
                    No new session notifications.
                  </p>
                ) : (
                  notifications.map((n) => (
                    <div
                      key={n.id}
                      className={`rounded-lg border p-2.5 ${
                        n.read
                          ? "border-transparent bg-[#0C0F12]"
                          : "border-[#252A30] bg-[#15191D]"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="text-xs font-medium text-[#F5F5F5]">
                          {n.title}
                        </p>
                        <span className="shrink-0 text-[10px] text-[#858D96]">
                          {n.time}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-[#858D96]">
                        {n.description}
                      </p>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={toggleSurfaceContrast}
          aria-label="Toggle surface contrast"
          title={
            surfaceContrast === "default"
              ? "Switch to elevated charcoal contrast"
              : "Switch to obsidian contrast"
          }
          className="flex h-9 w-9 items-center justify-center rounded-full border border-transparent text-[#D8DDE2] transition-colors hover:border-[#252A30] hover:bg-[#101316] cursor-pointer"
        >
          {surfaceContrast === "default" ? (
            <Moon className="h-[18px] w-[18px]" strokeWidth={1.8} />
          ) : (
            <SunMedium className="h-[18px] w-[18px]" strokeWidth={1.8} />
          )}
        </button>

        <div ref={avatarRef} className="relative">
          <button
            type="button"
            onClick={() => setAvatarOpen((prev) => !prev)}
            aria-label="Account menu"
            className="flex h-9 w-9 items-center justify-center rounded-full border border-[#252A30] bg-[#15191D] text-xs font-semibold text-[#F5F5F5] transition-colors hover:border-[#D8DDE2] cursor-pointer"
          >
            {initials}
          </button>

          {avatarOpen && (
            <div className="absolute right-0 mt-2 w-60 rounded-xl border border-[#252A30] bg-[#101316] p-2 shadow-2xl">
              <div className="border-b border-[#1D2227] px-2.5 py-2">
                <p className="truncate text-xs font-semibold text-[#F5F5F5]">
                  {user?.full_name ?? "User"}
                </p>
                <p className="truncate text-[11px] text-[#858D96]">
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
                  className="w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-[#B7BDC4] hover:bg-[#15191D] hover:text-[#F5F5F5] cursor-pointer"
                >
                  Manage Documents
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAvatarOpen(false);
                    router.push("/projects");
                  }}
                  className="w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-[#B7BDC4] hover:bg-[#15191D] hover:text-[#F5F5F5] cursor-pointer"
                >
                  Manage Projects
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAvatarOpen(false);
                    router.push("/settings");
                  }}
                  className="w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-[#B7BDC4] hover:bg-[#15191D] hover:text-[#F5F5F5] cursor-pointer"
                >
                  Workspace Settings
                </button>
                <div className="my-1 border-t border-[#1D2227]" />
                <button
                  type="button"
                  onClick={() => void handleLogout()}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-[#EF4444] hover:bg-[#EF4444]/10 cursor-pointer"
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
