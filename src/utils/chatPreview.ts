export function buildPreviewAssistantReply(
  prompt: string,
  contextDocs: string[],
  totalDocsCount: number,
  activeAgentsCount: number
): string {
  const lower = prompt.toLowerCase();
  const docHint =
    contextDocs.length > 0
      ? contextDocs.join(", ")
      : "Project_Proposal.pdf, System_Architecture.docx";

  if (lower.includes("code") || lower.includes("typescript") || lower.includes("python")) {
    return `Here is a code analysis pass from **RAIHA Analysis Agent** (Phase 1 UI preview):

- **Target Scope:** Ingestion & chunking pipeline (${docHint})
- **Key Observations:**
  - Enforce deterministic chunk boundaries before embedding to prevent vector drift.
  - Validate MIME signatures alongside extensions prior to parser dispatch.

\`\`\`typescript
export async function ingestDocument(file: File, project: string) {
  const chunks = await splitIntoSemanticBlocks(await file.text(), 512, 64);
  return {
    fileName: file.name,
    project,
    chunkCount: chunks.length,
    status: "queued_for_qdrant",
  };
}
\`\`\``;
  }

  if (lower.includes("report") || lower.includes("executive")) {
    return `Here is the generated **EAIOS Executive Status Report** (Phase 1 preview):

### RAIHA Operational Snapshot

- **Knowledge Corpus:** ${totalDocsCount} tracked documents across enterprise projects
- **Active Orchestration:** ${activeAgentsCount} active agents currently ready in workspace
- **Highlights:**
  - RAG indexing schema aligned with Qdrant dense + sparse retrieval
  - Monochrome enterprise UI shell established for Dashboard, Documents, and AI Chat`;
  }

  return `Here is a structured synthesis for your request (Phase 1 UI preview):

### Context Analyzed: ${docHint}

- **Summary:** RAIHA coordinates document ingestion, semantic vector search, and LangGraph multi-agent reasoning in a unified enterprise workspace.
- **Recommended Next Actions:**
  - Inspect full source excerpts in the **Documents** workspace
  - Connect live FastAPI + Qdrant endpoints in **Phase 4** for real-time RAG inference`;
}
