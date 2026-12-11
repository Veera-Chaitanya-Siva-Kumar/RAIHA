import type { ChatConversation } from "@/types";

export const INITIAL_CONVERSATIONS: ChatConversation[] = [
  {
    id: "conv-1",
    title: "Analyze project documents",
    lastActivity: "2 hours ago",
    iconKey: "document",
    messages: [
      {
        id: "msg-1",
        role: "user",
        content: "Analyze the uploaded project document and give me a summary.",
        timestamp: "2 hours ago",
      },
      {
        id: "msg-2",
        role: "assistant",
        timestamp: "2 hours ago",
        feedback: null,
        content: `Here is a summary of your project document:

### Project: RAIHA — The Arcane Intelligence Core

- **Objective:** Build an enterprise AI operating system for knowledge management and intelligent automation.
- **Key Features:**
  - Document processing and semantic search
  - RAG-based AI assistant
  - Multi-agent orchestration with LangGraph
  - GitHub repository analysis and insights
  - Report generation and collaboration
- **Technology Stack:**
  Next.js, React, TypeScript, FastAPI, PostgreSQL, Qdrant, LLMs, LangGraph, Docker`,
      },
    ],
  },
  {
    id: "conv-2",
    title: "Explain system architecture",
    lastActivity: "5 hours ago",
    iconKey: "document",
    messages: [
      {
        id: "msg-2-1",
        role: "user",
        content: "Explain the RAIHA orchestration pipeline and show the FastAPI entry point pattern.",
        timestamp: "5 hours ago",
      },
      {
        id: "msg-2-2",
        role: "assistant",
        timestamp: "5 hours ago",
        feedback: null,
        content: `RAIHA separates UI presentation, retrieval indexing, and multi-agent execution into cleanly decoupled layers:

- **Ingestion Layer:** Normalizes PDF, DOCX, CSV, and source files into semantic chunks stored in **Qdrant** with relational metadata in **PostgreSQL**.
- **Orchestration Layer:** **LangGraph** coordinates the Triage, RAG, Analysis, and Report agents using typed state graphs.
- **Gateway Pattern:** FastAPI exposes streaming SSE endpoints for low-latency token delivery:

\`\`\`python
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

app = FastAPI(title="RAIHA Core API")

@app.post("/v1/chat/stream")
async def stream_query(payload: dict):
    async def event_generator():
        yield "data: {\\"status\\": \\"retrieving_context\\"}\\n\\n"
        yield "data: {\\"token\\": \\"Analysis complete.\\"}\\n\\n"
    return StreamingResponse(event_generator(), media_type="text/event-stream")
\`\`\`

Use the **Documents** workspace to inspect the source specifications referenced in this architecture.`,
      },
    ],
  },
  {
    id: "conv-3",
    title: "Generate test cases",
    lastActivity: "1 day ago",
    iconKey: "document",
    messages: [
      {
        id: "msg-3-1",
        role: "user",
        content: "Generate unit test cases for the document chunking service.",
        timestamp: "1 day ago",
      },
      {
        id: "msg-3-2",
        role: "assistant",
        timestamp: "1 day ago",
        feedback: null,
        content: `Here is a focused test suite covering token window bounds, overlap preservation, and empty payload handling:

\`\`\`typescript
import { describe, expect, it } from "vitest";
import { chunkDocument } from "@/services/chunker";

describe("chunkDocument", () => {
  it("preserves configured overlap across adjacent chunks", () => {
    const text = Array.from({ length: 120 }, (_, i) => \`word\${i}\`).join(" ");
    const chunks = chunkDocument(text, { maxTokens: 50, overlap: 10 });

    expect(chunks.length).toBeGreaterThan(2);
    expect(chunks[1].startsWith("word40")).toBe(true);
  });

  it("returns an empty array for whitespace-only input", () => {
    expect(chunkDocument("   \\n\\t  ", { maxTokens: 50, overlap: 10 })).toEqual([]);
  });
});
\`\`\``,
      },
    ],
  },
  {
    id: "conv-4",
    title: "Summarize research paper",
    lastActivity: "1 day ago",
    iconKey: "document",
    messages: [
      {
        id: "msg-4-1",
        role: "user",
        content: "Summarize the key takeaways from Research_Paper.pdf.",
        timestamp: "1 day ago",
      },
      {
        id: "msg-4-2",
        role: "assistant",
        timestamp: "1 day ago",
        feedback: null,
        content: `### Research_Paper.pdf — Key Takeaways

- **Core Finding:** Hybrid retrieval (dense embeddings + BM25 lexical matching) combined with query decomposition improves precision@5 by **27.4%** on multi-hop enterprise queries.
- **Chunking Strategy:** 512-token semantic blocks with 64-token overlap minimize boundary loss on API specs and architectural tables.
- **Recommended Next Step:** Keep hierarchical document headers attached to each vector payload in Qdrant.`,
      },
    ],
  },
  {
    id: "conv-5",
    title: "GitHub repo analysis",
    lastActivity: "2 days ago",
    iconKey: "chat",
    messages: [
      {
        id: "msg-5-1",
        role: "user",
        content: "Give me the latest status from the GitHub repository analysis.",
        timestamp: "2 days ago",
      },
      {
        id: "msg-5-2",
        role: "assistant",
        timestamp: "2 days ago",
        feedback: null,
        content: `### GitHub Repository Analysis Summary

- **Modules Scanned:** 42 TypeScript & Python files across core services
- **Dependency Health:** Zero critical advisories detected in baseline manifest
- **Architecture Observations:**
  - Clean separation between domain types and presentation components
  - Opportunity to centralize retry backoff in the vector client wrapper`,
      },
    ],
  },
];

export const QUICK_CHAT_ACTIONS = [
  {
    label: "Summarize document",
    prompt: "Summarize Project_Proposal.pdf and highlight the key milestones and architecture stack.",
  },
  {
    label: "Analyze code",
    prompt: "Analyze our TypeScript ingestion pipeline for edge cases and performance improvements.",
  },
  {
    label: "Generate report",
    prompt: "Generate an executive status report covering active agents, documents, and knowledge growth.",
  },
  {
    label: "Find information",
    prompt: "Find all references to Qdrant vector indexing and LangGraph orchestration across indexed docs.",
  },
  {
    label: "Explain concept",
    prompt: "Explain how hybrid dense + sparse retrieval improves enterprise RAG precision.",
  },
];
