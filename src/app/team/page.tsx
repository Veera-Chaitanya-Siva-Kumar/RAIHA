import React from "react";
import { PhasePreviewPage } from "@/components/ui/PhasePreviewPage";

export default function TeamPage() {
  return (
    <PhasePreviewPage
      title="Team"
      subtitle="Manage workspace members, enterprise roles, permissions, and collaboration logs."
      phase="Phase 3"
      plannedModules={[
        "Team Members Directory",
        "Role-Based Access Control",
        "Workspace Invitations",
        "Member Activity History",
      ]}
    />
  );
}
