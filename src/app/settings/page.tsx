import React from "react";
import { PhasePreviewPage } from "@/components/ui/PhasePreviewPage";

export default function SettingsPage() {
  return (
    <PhasePreviewPage
      title="Settings"
      subtitle="Configure profile details, AI model providers, API keys, integrations, and security."
      phase="Phase 3"
      plannedModules={[
        "Profile & Workspace Preferences",
        "Appearance & Contrast Controls",
        "AI Model & LLM Configuration",
        "API Keys & Integrations",
        "Security & Notification Rules",
      ]}
    />
  );
}
