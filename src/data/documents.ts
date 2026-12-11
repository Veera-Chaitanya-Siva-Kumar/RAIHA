import type { DocumentFileType } from "@/types";

export interface DemoDocumentItem {
  id: string;
  name: string;
  type: DocumentFileType;
  project: string;
  sizeBytes: number;
  sizeLabel: string;
  uploadedAt: string;
  uploadedTimestamp: number;
  chunksCount: number;
  isDemo?: boolean;
  previewSummary: string;
  previewContent: string;
}

export const INITIAL_DOCUMENTS: DemoDocumentItem[] = [
  {
    id: "doc-1",
    name: "Project_Proposal.pdf",
    type: "PDF",
    project: "RAIHA",
    sizeBytes: 2516582,
    sizeLabel: "2.4 MB",
    uploadedAt: "2 hours ago",
    uploadedTimestamp: 1791100800000 - 2 * 3600 * 1000,
    chunksCount: 184,
    isDemo: true,
    previewSummary:
      "Executive blueprint for RAIHA — The Arcane Intelligence Core, defining EAIOS capabilities, LangGraph multi-agent orchestration, and Qdrant vector indexing.",
    previewContent: `RAIHA — THE ARCANE INTELLIGENCE CORE (EAIOS)
Project Proposal v2.1

1. Executive Summary
RAIHA serves as a unified Enterprise AI Operating System consolidating document intelligence, semantic RAG retrieval, autonomous agent workflows, and repository analysis in a single monochrome command surface.

2. Core Architecture
- Frontend: Next.js, React, TypeScript, Tailwind CSS
- Orchestration: FastAPI + LangGraph state machines
- Storage: PostgreSQL (metadata) & Qdrant (dense + sparse vector embeddings)
- Deployment: Containerized Docker microservices with strict RBAC

3. Success Criteria
- Sub-400ms semantic query retrieval across 100K+ document chunks
- Auditable agent tool invocations with human-in-the-loop checkpoints`,
  },
  {
    id: "doc-2",
    name: "System_Architecture.docx",
    type: "DOCX",
    project: "RAIHA",
    sizeBytes: 1887436,
    sizeLabel: "1.8 MB",
    uploadedAt: "5 hours ago",
    uploadedTimestamp: 1791100800000 - 5 * 3600 * 1000,
    chunksCount: 142,
    isDemo: true,
    previewSummary:
      "Detailed technical specification covering API gateways, event queues, chunking pipelines, and agent state persistence.",
    previewContent: `SYSTEM ARCHITECTURE SPECIFICATION
Component Topology & Data Flows

1. Ingestion Pipeline
Documents enter via multipart upload -> MIME verification -> structural parser (PyMuPDF / python-docx) -> semantic token splitter (512 tokens, 64 overlap) -> embedding worker -> Qdrant collection.

2. Agent Mesh
- Triage Agent: classifies incoming requests and routes to domain workers.
- RAG Agent: executes hybrid dense+BM25 search with reciprocal rank fusion.
- Analysis Agent: parses ASTs and architecture diagrams.
- Report Agent: compiles Markdown and PDF deliverables.`,
  },
  {
    id: "doc-3",
    name: "Research_Paper.pdf",
    type: "PDF",
    project: "Literature",
    sizeBytes: 3250585,
    sizeLabel: "3.1 MB",
    uploadedAt: "1 day ago",
    uploadedTimestamp: 1791100800000 - 24 * 3600 * 1000,
    chunksCount: 268,
    isDemo: true,
    previewSummary:
      "Benchmarking hybrid retrieval-augmented generation and hierarchical graph memory in enterprise multi-agent systems.",
    previewContent: `HIERARCHICAL MEMORY FOR ENTERPRISE AI OPERATING SYSTEMS
Abstract

We evaluate multi-hop enterprise question answering across heterogeneous repositories combining tabular CSVs, technical specifications, and source code. Hybrid retrieval paired with agentic query decomposition improves precision@5 by 27.4% over baseline dense-only embeddings.`,
  },
  {
    id: "doc-4",
    name: "Dataset_50k.csv",
    type: "CSV",
    project: "Knowledge Base",
    sizeBytes: 13002342,
    sizeLabel: "12.4 MB",
    uploadedAt: "1 day ago",
    uploadedTimestamp: 1791100800000 - 28 * 3600 * 1000,
    chunksCount: 1240,
    isDemo: true,
    previewSummary:
      "50,000 normalized enterprise support & engineering tickets used for triage classification benchmarks.",
    previewContent: `ticket_id,category,severity,component,resolution_hours
EAI-10421,RAG_Retrieval,High,qdrant-connector,2.4
EAI-10422,Auth_RBAC,Medium,session-middleware,4.1
EAI-10423,UI_Layout,Low,documents-table,1.2
EAI-10424,Agent_Timeout,High,langgraph-runner,3.8
EAI-10425,Parser_PDF,Medium,ingestion-worker,2.0`,
  },
  {
    id: "doc-5",
    name: "API_Documentation.pdf",
    type: "PDF",
    project: "Backend",
    sizeBytes: 1258291,
    sizeLabel: "1.2 MB",
    uploadedAt: "2 days ago",
    uploadedTimestamp: 1791100800000 - 48 * 3600 * 1000,
    chunksCount: 96,
    isDemo: true,
    previewSummary:
      "OpenAPI v3.1 contract reference for /v1/documents, /v1/chat/completions, /v1/agents, and /v1/knowledge endpoints.",
    previewContent: `RAIHA REST & STREAMING API REFERENCE

POST /api/v1/documents/ingest
  Content-Type: multipart/form-data
  Body: file, project_id, chunk_strategy

POST /api/v1/chat/stream
  Content-Type: application/json
  Returns Server-Sent Events (SSE) with citation spans and agent trace IDs.`,
  },
  {
    id: "doc-6",
    name: "UI_Design.fig",
    type: "FIGMA",
    project: "Frontend",
    sizeBytes: 9017753,
    sizeLabel: "8.6 MB",
    uploadedAt: "2 days ago",
    uploadedTimestamp: 1791100800000 - 54 * 3600 * 1000,
    chunksCount: 44,
    isDemo: true,
    previewSummary:
      "Master monochrome enterprise design tokens, sidebar navigation system, Dashboard data cards, and AI Chat workspace frames.",
    previewContent: `FIGMA DESIGN TOKENS EXPORT (MONOCHROME ENTERPRISE)
Backgrounds: #080A0C (Main), #050607 (Sidebar), #101316 (Card), #15191D (Surface)
Borders: #252A30 (Default), #1D2227 (Divider), #D8DDE2 (Active)
Typography: Geist / Inter — Headings 600-700, Body 400-500`,
  },
  {
    id: "doc-7",
    name: "Meeting_Notes.txt",
    type: "TXT",
    project: "Team",
    sizeBytes: 122880,
    sizeLabel: "120 KB",
    uploadedAt: "3 days ago",
    uploadedTimestamp: 1791100800000 - 72 * 3600 * 1000,
    chunksCount: 18,
    isDemo: true,
    previewSummary:
      "Architecture sync notes covering Phase 1 frontend milestones, design QA, and Qdrant schema review.",
    previewContent: `RAIHA Weekly Engineering Sync — Notes
Attendees: Veera Chaitanya, Architecture & Frontend Leads

Decisions:
1. Lock Phase 1 around Dashboard, Documents, and AI Chat workspaces.
2. Keep global visual palette strictly monochrome with semantic-only status accents.
3. Defer live FastAPI/Qdrant integration to Phase 4 after UI/UX signoff.`,
  },
  {
    id: "doc-8",
    name: "EAIOS_Overview.pdf",
    type: "PDF",
    project: "Reference",
    sizeBytes: 3040870,
    sizeLabel: "2.9 MB",
    uploadedAt: "3 days ago",
    uploadedTimestamp: 1791100800000 - 80 * 3600 * 1000,
    chunksCount: 215,
    isDemo: true,
    previewSummary:
      "Comprehensive whitepaper positioning EAIOS (Enterprise AI Operating System) security, governance, and multi-agent capabilities.",
    previewContent: `EAIOS — ENTERPRISE AI OPERATING SYSTEM OVERVIEW
Identity: RAIHA (The Arcane Intelligence Core)

EAIOS unifies unstructured enterprise knowledge, deterministic tool execution, and conversational reasoning under an auditable governance layer designed for engineering, research, and operations teams.`,
  },
];
