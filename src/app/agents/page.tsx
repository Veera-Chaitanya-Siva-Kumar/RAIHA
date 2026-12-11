import React from "react";
import { PhasePreviewPage } from "@/components/ui/PhasePreviewPage";

export default function AgentsPage() {
  return (
    <PhasePreviewPage
      title="Agents"
      subtitle="Orchestrate Triage, RAG, Analysis, and Report agents across enterprise workflows."
      phase="Phase 2"
      plannedModules={[
        "Triage, RAG, Analysis & Report Cards",
        "Create / Edit / Delete Agents",
        "Execution History & Logs",
        "Tool & Permission Configuration",
        "LangGraph Workflow Binding",
        "Real-time Agent Telemetry",
      ]}
    />
  );
}
