import React from "react";
import { PhasePreviewPage } from "@/components/ui/PhasePreviewPage";

export default function ReportsPage() {
  return (
    <PhasePreviewPage
      title="Reports"
      subtitle="Generate, preview, and export structured PDF and DOCX deliverables."
      phase="Phase 3"
      plannedModules={[
        "Generated Reports Library",
        "Category Filtering",
        "Interactive Report Preview",
        "Export to PDF & DOCX",
        "Automated Report Builder",
      ]}
    />
  );
}
