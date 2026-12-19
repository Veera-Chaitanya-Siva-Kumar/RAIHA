"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Bell,
  CheckCircle2,
  Cpu,
  Database,
  Info,
  KeyRound,
  LayoutGrid,
  Moon,
  Palette,
  RefreshCw,
  Save,
  Server,
  ShieldCheck,
  Sun,
  User,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CosmicTabs } from "@/components/ui/CosmicTabs";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { ApiError } from "@/lib/api/client";
import {
  changePasswordApi,
  fetchSettingsWorkspace,
  updatePreferencesApi,
  updateProfileApi,
} from "@/lib/api/settings";
import type { ApiSettingsWorkspace } from "@/lib/api/types";
import { setActiveTheme, type ThemeMode } from "@/lib/theme/themeUtils";

type SettingsSectionTab =
  | "all"
  | "profile"
  | "ai"
  | "notifications"
  | "security"
  | "system";

export function SettingsView() {
  const { isAuthenticated, isInitializing, refreshUser } = useAuth();
  const { theme, addToast, refreshPreferences } = useApp();

  const [activeTab, setActiveTab] = useState<SettingsSectionTab>("all");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [workspace, setWorkspace] = useState<ApiSettingsWorkspace | null>(null);

  // Profile state
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileError, setProfileError] = useState<string | null>(null);

  // AI Preferences state
  const [preferredProvider, setPreferredProvider] = useState("");
  const [preferredModel, setPreferredModel] = useState("");
  const [savingAi, setSavingAi] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);

  // Notifications state
  const [inAppEnabled, setInAppEnabled] = useState(true);
  const [docAlerts, setDocAlerts] = useState(true);
  const [agentAlerts, setAgentAlerts] = useState(true);
  const [savingNotifs, setSavingNotifs] = useState(false);

  // Security password state
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [savingPassword, setSavingPassword] = useState(false);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  const hydrateFromResponse = useCallback((res: ApiSettingsWorkspace) => {
    setWorkspace(res);
    setFullName(res.profile.full_name);
    setEmail(res.profile.email);
    setPreferredProvider(res.preferences.preferred_ai_provider ?? "");
    setPreferredModel(res.preferences.preferred_ai_model ?? "");
    setInAppEnabled(res.preferences.in_app_notifications_enabled);
    setDocAlerts(res.preferences.document_status_alerts);
    setAgentAlerts(res.preferences.agent_completion_alerts);
  }, []);

  const loadSettings = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      setLoadError(null);
      try {
        const res = await fetchSettingsWorkspace();
        hydrateFromResponse(res);
      } catch (err) {
        setLoadError(
          err instanceof ApiError
            ? err.message
            : "Unable to load Settings from backend."
        );
      } finally {
        setLoading(false);
      }
    },
    [hydrateFromResponse]
  );

  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    let active = true;
    fetchSettingsWorkspace()
      .then((res) => {
        if (!active) return;
        hydrateFromResponse(res);
        setLoadError(null);
      })
      .catch((err) => {
        if (!active) return;
        setLoadError(
          err instanceof ApiError
            ? err.message
            : "Unable to load Settings from backend."
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [isInitializing, isAuthenticated, hydrateFromResponse]);

  const providers = useMemo(
    () => workspace?.system_info.providers ?? [],
    [workspace?.system_info.providers]
  );
  const models = useMemo(
    () => workspace?.system_info.models ?? [],
    [workspace?.system_info.models]
  );

  const filteredModels = useMemo(() => {
    if (!preferredProvider) {
      return models.filter((m) => m.configured);
    }
    return models.filter(
      (m) => m.provider.toLowerCase() === preferredProvider.toLowerCase()
    );
  }, [models, preferredProvider]);

  function handleProviderChange(nextProv: string) {
    setPreferredProvider(nextProv);
    setAiError(null);
    if (nextProv && preferredModel) {
      const matched = models.find((m) => m.logical_id === preferredModel);
      if (matched && matched.provider.toLowerCase() !== nextProv.toLowerCase()) {
        setPreferredModel("");
      }
    }
  }

  function handleModelChange(nextModel: string) {
    setPreferredModel(nextModel);
    setAiError(null);
    if (nextModel) {
      const matched = models.find((m) => m.logical_id === nextModel);
      if (matched) setPreferredProvider(matched.provider);
    }
  }

  async function handleSaveProfile(e: React.FormEvent) {
    e.preventDefault();
    const cleanedName = fullName.trim();
    const cleanedEmail = email.trim();
    if (cleanedName.length < 2) {
      setProfileError("Full name must contain at least 2 characters.");
      return;
    }
    if (!cleanedEmail || !cleanedEmail.includes("@")) {
      setProfileError("Please provide a valid email address.");
      return;
    }

    setSavingProfile(true);
    setProfileError(null);
    try {
      const updatedUser = await updateProfileApi({
        full_name: cleanedName,
        email: cleanedEmail,
      });
      await refreshUser();
      setWorkspace((prev) =>
        prev ? { ...prev, profile: updatedUser } : prev
      );
      addToast({ title: "Profile updated", variant: "success" });
    } catch (err) {
      setProfileError(
        err instanceof Error ? err.message : "Failed to update profile."
      );
    } finally {
      setSavingProfile(false);
    }
  }

  async function handleSelectTheme(nextMode: ThemeMode) {
    if (theme !== nextMode) {
      setActiveTheme(nextMode);
      addToast({
        title:
          nextMode === "light" ? "Light mode enabled" : "Dark mode enabled",
        variant: "default",
      });
    }
    try {
      const updatedPrefs = await updatePreferencesApi({
        theme_preference: nextMode,
      });
      setWorkspace((prev) =>
        prev ? { ...prev, preferences: updatedPrefs } : prev
      );
      await refreshPreferences();
    } catch {
      // Theme already applied in client storage cleanly
    }
  }

  async function handleSaveAiPreferences(e: React.FormEvent) {
    e.preventDefault();
    setSavingAi(true);
    setAiError(null);
    try {
      const updated = await updatePreferencesApi({
        preferred_ai_provider: preferredProvider || null,
        preferred_ai_model: preferredModel || null,
      });
      setWorkspace((prev) =>
        prev ? { ...prev, preferences: updated } : prev
      );
      await refreshPreferences();
      addToast({ title: "AI preferences saved", variant: "success" });
    } catch (err) {
      setAiError(
        err instanceof Error ? err.message : "Failed to save AI preferences."
      );
    } finally {
      setSavingAi(false);
    }
  }

  async function handleSaveNotifications(e: React.FormEvent) {
    e.preventDefault();
    setSavingNotifs(true);
    try {
      const updated = await updatePreferencesApi({
        in_app_notifications_enabled: inAppEnabled,
        document_status_alerts: docAlerts,
        agent_completion_alerts: agentAlerts,
      });
      setWorkspace((prev) =>
        prev ? { ...prev, preferences: updated } : prev
      );
      await refreshPreferences();
      addToast({ title: "Notification preferences saved", variant: "success" });
    } catch (err) {
      addToast({
        title:
          err instanceof Error
            ? err.message
            : "Failed to save notification rules.",
        variant: "error",
      });
    } finally {
      setSavingNotifs(false);
    }
  }

  async function handleChangePassword(e: React.FormEvent) {
    e.preventDefault();
    setPasswordError(null);
    if (!currentPassword) {
      setPasswordError("Current password is required.");
      return;
    }
    if (newPassword.length < 8) {
      setPasswordError("New password must be at least 8 characters.");
      return;
    }
    if (!/[A-Za-z]/.test(newPassword) || !/\d/.test(newPassword)) {
      setPasswordError(
        "New password must include at least one letter and one digit."
      );
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError("New password and confirmation do not match.");
      return;
    }

    setSavingPassword(true);
    try {
      await changePasswordApi({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      addToast({ title: "Password updated successfully", variant: "success" });
    } catch (err) {
      setPasswordError(
        err instanceof Error ? err.message : "Failed to change password."
      );
    } finally {
      setSavingPassword(false);
    }
  }

  const showSection = (section: Exclude<SettingsSectionTab, "all">) =>
    activeTab === "all" || activeTab === section;

  const profileInitials = useMemo(() => {
    const raw = (fullName || workspace?.profile.full_name || "R").trim();
    return raw
      .split(/\s+/)
      .map((p) => p[0])
      .join("")
      .slice(0, 2)
      .toUpperCase();
  }, [fullName, workspace?.profile.full_name]);

  return (
    <div className="space-y-6">
      {/* Cosmic Lunar Hero */}
      <CosmicPageHero
        title="Settings"
        description="Manage your profile, appearance theme, AI Core defaults, notification rules, account security, and system status."
        artwork="lunar-surface"
        eyebrow={
          <>
            <span>Preferences &amp; System</span>
            <span>•</span>
            <span>{workspace?.system_info.app_name ?? "RAIHA"}</span>
          </>
        }
        actions={
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => void loadSettings(false)}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        }
      />

      {/* Load error */}
      {loadError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-xs text-red-400"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{loadError}</span>
          </div>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void loadSettings(false)}
          >
            Retry
          </Button>
        </div>
      )}

      {/* Cosmic Section Tabs */}
      <CosmicTabs<SettingsSectionTab>
        ariaLabel="Settings Sections"
        value={activeTab}
        onChange={setActiveTab}
        items={[
          { id: "all", label: "All Sections", icon: <LayoutGrid className="h-3.5 w-3.5" /> },
          { id: "profile", label: "Profile & Appearance", icon: <User className="h-3.5 w-3.5" /> },
          { id: "ai", label: "AI Preferences", icon: <Cpu className="h-3.5 w-3.5" /> },
          { id: "notifications", label: "Notifications", icon: <Bell className="h-3.5 w-3.5" /> },
          { id: "security", label: "Security", icon: <ShieldCheck className="h-3.5 w-3.5" /> },
          { id: "system", label: "System Info", icon: <Server className="h-3.5 w-3.5" /> },
        ]}
      />

      {loading ? (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <Skeleton className="h-64 rounded-xl" />
          <Skeleton className="h-64 rounded-xl" />
          <Skeleton className="h-64 rounded-xl" />
          <Skeleton className="h-64 rounded-xl" />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* A. Profile */}
          {showSection("profile") && (
            <Card variant="glass" className="relative overflow-hidden p-5 space-y-4">
              <CosmicBackdrop variant="spiral-galaxy" placement="corner" withFlares={false} />
              <div className="relative z-10 flex items-center justify-between border-b border-[var(--border-divider)] pb-3">
                <div className="flex items-center gap-2">
                  <User className="h-4 w-4 text-[var(--text-secondary)]" />
                  <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                    Profile
                  </h2>
                </div>
                {workspace?.profile && (
                  <TypeBadge label={workspace.profile.role} />
                )}
              </div>

              <div className="relative z-10 flex items-center gap-3 rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 p-3">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-hover)] bg-[var(--bg-surface)] text-xs font-semibold text-[var(--text-strong)]">
                  {profileInitials}
                </div>
                <div className="min-w-0">
                  <p className="truncate text-xs font-semibold text-[var(--text-strong)]">
                    {fullName || workspace?.profile.full_name || "RAIHA User"}
                  </p>
                  <p className="truncate text-[11px] text-[var(--text-muted)]">
                    {email || workspace?.profile.email}
                  </p>
                </div>
              </div>

              {profileError && (
                <div
                  role="alert"
                  className="relative z-10 flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>{profileError}</span>
                </div>
              )}

              <form onSubmit={handleSaveProfile} className="relative z-10 space-y-3">
                <div>
                  <label
                    htmlFor="settings-profile-name"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Full Name
                  </label>
                  <input
                    id="settings-profile-name"
                    type="text"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    maxLength={150}
                    className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>

                <div>
                  <label
                    htmlFor="settings-profile-email"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Email Address
                  </label>
                  <input
                    id="settings-profile-email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>

                {workspace?.profile && (
                  <p className="text-[11px] text-[var(--text-muted)]">
                    Account created{" "}
                    {new Date(workspace.profile.created_at).toLocaleDateString()}
                  </p>
                )}

                <div className="flex justify-end pt-1">
                  <Button
                    type="submit"
                    size="sm"
                    variant="primary"
                    disabled={savingProfile}
                  >
                    <Save className="h-3.5 w-3.5" />
                    {savingProfile ? "Saving..." : "Save Profile"}
                  </Button>
                </div>
              </form>
            </Card>
          )}

          {/* C. Appearance */}
          {showSection("profile") && (
            <Card variant="glass" className="relative overflow-hidden p-5 space-y-4">
              <CosmicBackdrop variant="lunar-surface" placement="corner" withFlares={false} />
              <div className="relative z-10 flex items-center justify-between border-b border-[var(--border-divider)] pb-3">
                <div className="flex items-center gap-2">
                  <Palette className="h-4 w-4 text-[var(--text-secondary)]" />
                  <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                    Appearance
                  </h2>
                </div>
                <StatusPill
                  dot
                  tone="info"
                  label={theme === "light" ? "Light Mode" : "Dark Mode"}
                />
              </div>

              <p className="relative z-10 text-xs text-[var(--text-muted)]">
                Choose the interface contrast theme applied across all RAIHA workspaces. Changes synchronize immediately with the header theme toggle.
              </p>

              <div className="relative z-10 grid grid-cols-2 gap-3">
                <button
                  type="button"
                  onClick={() => void handleSelectTheme("dark")}
                  className={`flex flex-col items-start gap-2.5 rounded-xl border p-4 text-left transition-all cursor-pointer ${
                    theme === "dark"
                      ? "border-[var(--cosmic-rim-active)] bg-[var(--bg-surface)] shadow-[var(--cosmic-glow-soft)]"
                      : "border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 hover:border-[var(--cosmic-rim-hover)]"
                  }`}
                >
                  <div className="flex w-full items-center justify-between">
                    <Moon className="h-4 w-4 text-[var(--text-strong)]" />
                    {theme === "dark" && (
                      <CheckCircle2 className="h-4 w-4 text-[#10B981]" />
                    )}
                  </div>
                  <div>
                    <p className="text-xs font-semibold text-[var(--text-strong)]">
                      Dark Mode
                    </p>
                    <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                      Obsidian monochrome workspace
                    </p>
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => void handleSelectTheme("light")}
                  className={`flex flex-col items-start gap-2.5 rounded-xl border p-4 text-left transition-all cursor-pointer ${
                    theme === "light"
                      ? "border-[var(--cosmic-rim-active)] bg-[var(--bg-surface)] shadow-[var(--cosmic-glow-soft)]"
                      : "border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 hover:border-[var(--cosmic-rim-hover)]"
                  }`}
                >
                  <div className="flex w-full items-center justify-between">
                    <Sun className="h-4 w-4 text-[var(--text-strong)]" />
                    {theme === "light" && (
                      <CheckCircle2 className="h-4 w-4 text-[#10B981]" />
                    )}
                  </div>
                  <div>
                    <p className="text-xs font-semibold text-[var(--text-strong)]">
                      Light Mode
                    </p>
                    <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                      High-clarity daylight palette
                    </p>
                  </div>
                </button>
              </div>
            </Card>
          )}

          {/* B. AI Preferences */}
          {showSection("ai") && (
            <Card variant="glass" className="p-5 space-y-4">
              <div className="flex items-center justify-between border-b border-[var(--border-divider)] pb-3">
                <div className="flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-[var(--text-secondary)]" />
                  <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                    AI Preferences
                  </h2>
                </div>
                <TypeBadge
                  label={`${workspace?.system_info.configured_providers_count ?? 0}/${workspace?.system_info.total_providers_count ?? 0} Configured`}
                />
              </div>

              {aiError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>{aiError}</span>
                </div>
              )}

              <form onSubmit={handleSaveAiPreferences} className="space-y-3">
                <div>
                  <label
                    htmlFor="settings-ai-provider"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Preferred AI Provider
                  </label>
                  <select
                    id="settings-ai-provider"
                    value={preferredProvider}
                    onChange={(e) => handleProviderChange(e.target.value)}
                    className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  >
                    <option value="">Server Runtime Default (Auto)</option>
                    {providers.map((p) => (
                      <option
                        key={p.id}
                        value={p.id}
                        disabled={!p.configured}
                      >
                        {p.display_name}{" "}
                        {p.configured ? "(Configured)" : "(Unavailable)"}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="settings-ai-model"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Preferred Model
                  </label>
                  <select
                    id="settings-ai-model"
                    value={preferredModel}
                    onChange={(e) => handleModelChange(e.target.value)}
                    className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  >
                    <option value="">Provider Default Model</option>
                    {filteredModels.map((m) => (
                      <option
                        key={m.logical_id}
                        value={m.logical_id}
                        disabled={!m.configured}
                      >
                        {m.display_name} ({m.provider})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1.5 pt-1">
                  <span className="block text-[11px] font-medium text-[var(--text-secondary)]">
                    Provider Readiness
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {providers.map((p) => (
                      <StatusPill
                        key={p.id}
                        dot
                        tone={p.configured ? "success" : "neutral"}
                        label={p.display_name}
                      />
                    ))}
                  </div>
                </div>

                <div className="flex justify-end pt-1">
                  <Button
                    type="submit"
                    size="sm"
                    variant="primary"
                    disabled={savingAi}
                  >
                    <Save className="h-3.5 w-3.5" />
                    {savingAi ? "Saving..." : "Save AI Preferences"}
                  </Button>
                </div>
              </form>
            </Card>
          )}

          {/* D. Notifications */}
          {showSection("notifications") && (
            <Card variant="glass" className="p-5 space-y-4">
              <div className="flex items-center justify-between border-b border-[var(--border-divider)] pb-3">
                <div className="flex items-center gap-2">
                  <Bell className="h-4 w-4 text-[var(--text-secondary)]" />
                  <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                    Notifications
                  </h2>
                </div>
                <TypeBadge label="In-App Only" />
              </div>

              <div className="flex items-start gap-2 rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 p-2.5 text-[11px] text-[var(--text-muted)]">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--text-secondary)]" />
                <span>
                  Outbound email notifications are unavailable because no SMTP/email provider is configured. These toggles persist supported in-app workspace alert preferences.
                </span>
              </div>

              <form onSubmit={handleSaveNotifications} className="space-y-2.5">
                <label className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5 cursor-pointer hover:border-[var(--cosmic-rim-hover)] transition-colors">
                  <div>
                    <span className="block text-xs font-medium text-[var(--text-primary)]">
                      In-App Toast Notifications
                    </span>
                    <span className="block text-[11px] text-[var(--text-muted)]">
                      Show feedback alerts for workspace saves and actions
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={inAppEnabled}
                    onChange={(e) => setInAppEnabled(e.target.checked)}
                    className="h-4 w-4 accent-[var(--text-primary)] cursor-pointer"
                  />
                </label>

                <label className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5 cursor-pointer hover:border-[var(--cosmic-rim-hover)] transition-colors">
                  <div>
                    <span className="block text-xs font-medium text-[var(--text-primary)]">
                      Document Processing Status Alerts
                    </span>
                    <span className="block text-[11px] text-[var(--text-muted)]">
                      Alert when extraction and vector indexing complete or fail
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={docAlerts}
                    onChange={(e) => setDocAlerts(e.target.checked)}
                    className="h-4 w-4 accent-[var(--text-primary)] cursor-pointer"
                  />
                </label>

                <label className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5 cursor-pointer hover:border-[var(--cosmic-rim-hover)] transition-colors">
                  <div>
                    <span className="block text-xs font-medium text-[var(--text-primary)]">
                      Agent &amp; Report Completion Alerts
                    </span>
                    <span className="block text-[11px] text-[var(--text-muted)]">
                      Notify when agent runs or generated reports finish
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={agentAlerts}
                    onChange={(e) => setAgentAlerts(e.target.checked)}
                    className="h-4 w-4 accent-[var(--text-primary)] cursor-pointer"
                  />
                </label>

                <div className="flex justify-end pt-1">
                  <Button
                    type="submit"
                    size="sm"
                    variant="primary"
                    disabled={savingNotifs}
                  >
                    <Save className="h-3.5 w-3.5" />
                    {savingNotifs ? "Saving..." : "Save Notifications"}
                  </Button>
                </div>
              </form>
            </Card>
          )}

          {/* E. Security */}
          {showSection("security") && (
            <Card variant="glass" className="p-5 space-y-4">
              <div className="flex items-center justify-between border-b border-[var(--border-divider)] pb-3">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-[var(--text-secondary)]" />
                  <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                    Security
                  </h2>
                </div>
                <TypeBadge label="Argon2id + JWT" />
              </div>

              <div className="grid grid-cols-2 gap-2.5 text-[11px]">
                <div className="rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 p-2.5">
                  <span className="block text-[var(--text-muted)]">Account Status</span>
                  <div className="mt-1">
                    <StatusPill
                      dot
                      tone={workspace?.profile.is_active ? "success" : "danger"}
                      label={workspace?.profile.is_active ? "Active" : "Inactive"}
                    />
                  </div>
                </div>
                <div className="rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 p-2.5">
                  <span className="block text-[var(--text-muted)]">Session Protection</span>
                  <span className="mt-1 block font-medium text-[var(--text-strong)]">
                    HttpOnly Cookie Refresh
                  </span>
                </div>
              </div>

              {passwordError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>{passwordError}</span>
                </div>
              )}

              <form onSubmit={handleChangePassword} className="space-y-3">
                <div>
                  <label
                    htmlFor="settings-current-password"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Current Password
                  </label>
                  <input
                    id="settings-current-password"
                    type="password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    autoComplete="current-password"
                    className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="settings-new-password"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      New Password
                    </label>
                    <input
                      id="settings-new-password"
                      type="password"
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                      autoComplete="new-password"
                      className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="settings-confirm-password"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Confirm New Password
                    </label>
                    <input
                      id="settings-confirm-password"
                      type="password"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      autoComplete="new-password"
                      className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                    />
                  </div>
                </div>

                <div className="flex justify-end pt-1">
                  <Button
                    type="submit"
                    size="sm"
                    variant="secondary"
                    disabled={savingPassword}
                  >
                    <KeyRound className="h-3.5 w-3.5" />
                    {savingPassword ? "Updating..." : "Update Password"}
                  </Button>
                </div>
              </form>
            </Card>
          )}

          {/* F. Application Information */}
          {showSection("system") && workspace && (
            <Card variant="glass" className="p-5 space-y-4">
              <div className="flex items-center justify-between border-b border-[var(--border-divider)] pb-3">
                <div className="flex items-center gap-2">
                  <Server className="h-4 w-4 text-[var(--text-secondary)]" />
                  <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                    Application Information
                  </h2>
                </div>
                <TypeBadge label={`v${workspace.system_info.app_version}`} />
              </div>

              <div className="space-y-2 text-xs">
                <div className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5">
                  <span className="text-[var(--text-muted)]">Application</span>
                  <span className="font-medium text-[var(--text-strong)]">
                    {workspace.system_info.app_name}
                  </span>
                </div>
                <div className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5">
                  <span className="text-[var(--text-muted)]">Environment</span>
                  <span className="font-medium text-[var(--text-strong)] capitalize">
                    {workspace.system_info.environment}
                  </span>
                </div>
                <div className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5">
                  <span className="flex items-center gap-1.5 text-[var(--text-muted)]">
                    <Database className="h-3.5 w-3.5" />
                    Backend &amp; Database
                  </span>
                  <StatusPill
                    dot
                    tone={workspace.system_info.database_status === "connected" ? "success" : "danger"}
                    label={
                      workspace.system_info.database_status === "connected"
                        ? "Connected"
                        : "Unavailable"
                    }
                  />
                </div>
                <div className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5">
                  <span className="text-[var(--text-muted)]">Vector Embeddings</span>
                  <StatusPill
                    dot
                    tone={workspace.system_info.embedding_enabled ? "success" : "warning"}
                    label={workspace.system_info.embedding_enabled ? "Enabled" : "Disabled"}
                  />
                </div>
                <div className="flex items-center justify-between rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2.5">
                  <span className="text-[var(--text-muted)]">AI Providers Ready</span>
                  <span className="font-mono font-medium tabular-nums text-[var(--text-strong)]">
                    {workspace.system_info.configured_providers_count} of{" "}
                    {workspace.system_info.total_providers_count}
                  </span>
                </div>
              </div>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
