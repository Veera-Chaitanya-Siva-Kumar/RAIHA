import React from "react";
import { PhasePreviewPage } from "@/components/ui/PhasePreviewPage";

export default function KnowledgeBasePage() {
  return (
    <PhasePreviewPage
      title="Knowledge Base"
      subtitle="Inspect vector chunks, embedding models, ingestion pipelines, and re-indexing controls."
      phase="Phase 2"
      plannedModules={[
        "Vector Chunks & Index Health",
        "Embedding Model Configuration",
        "Ingestion History Timeline",
        "Searchable Knowledge Records",
        "Re-indexing Controls",
        "Knowledge Source Connectors",
      ]}
    />
  );
}
