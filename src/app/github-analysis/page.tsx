import React from "react";
import { PhasePreviewPage } from "@/components/ui/PhasePreviewPage";

export default function GitHubAnalysisPage() {
  return (
    <PhasePreviewPage
      title="GitHub Analysis"
      subtitle="Connect repositories for automated code review, dependency audits, and architectural insights."
      phase="Phase 2"
      plannedModules={[
        "Repository URL Connector",
        "Branch & Commit Overview",
        "Code & Dependency Analysis",
        "Bug & Security Identification",
        "Architecture Insights",
        "Analysis Run History",
      ]}
    />
  );
}
