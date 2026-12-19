import type {
  ApiAgentExecutionToolTrace,
  ApiAgentWebCitation,
} from "@/lib/api/types";

export type DocumentFileType = "PDF" | "DOCX" | "CSV" | "FIGMA" | "TXT" | "CODE";

export interface DocumentItem {
  id: string;
  name: string;
  serverFilename: string;
  type: DocumentFileType;
  mimeType: string;
  project: string;
  projectId: string | null;
  sizeBytes: number;
  sizeLabel: string;
  uploadedAt: string;
  uploadedTimestamp: number;
  processingStatus: string;
  embeddingStatus: string;
  embeddedModel: string | null;
  embeddedDimensions: number | null;
  embeddedAt: string | null;
  embeddingErrorCode: string | null;
}

export interface ProjectItem {
  id: string;
  name: string;
  description: string | null;
  ownerId: string;
  status: string;
  documentCount: number;
  createdAt: string;
  updatedAt: string;
}

export type AgentStatus = "Active" | "Idle";

export interface AgentItem {
  id: string;
  name: string;
  description: string;
  status: AgentStatus;
  iconKey: "triage" | "rag" | "analysis" | "report";
  tasksCompleted: number;
}

export interface ActivityItem {
  id: string;
  title: string;
  description: string;
  timestamp: string;
  iconKey: "document" | "github" | "report" | "database" | "chat" | "project";
}

export interface StatCardConfig {
  id: string;
  value: string;
  label: string;
  subHighlight?: string;
  subText: string;
  iconKey: "documents" | "chunks" | "agents" | "sources";
  sparkline: number[];
}

export interface DocumentInsightSlice {
  name: string;
  value: number;
  color: string;
}

export interface KnowledgeGrowthPoint {
  date: string;
  chunks: number;
  label: string;
}

export interface ChatAttachment {
  id?: string;
  projectId?: string | null;
  name: string;
  type: string;
  size: string;
}

export interface ChatCitation {
  citationId: string;
  documentId: string;
  documentName: string;
  fileType: string;
  projectId: string | null;
  chunkId: string;
  chunkIndex: number;
  pageNumbers: number[];
  startChar: number;
  endChar: number;
  similarityScore: number;
  rerankScore?: number | null;
  finalRank?: number | null;
}

export interface ChatGroundingInfo {
  groundingStatus: "grounded" | "partially_grounded" | "insufficient_evidence";
  insufficientEvidence: boolean;
  validationStatus: "valid" | "sanitized" | "insufficient_evidence" | "malformed_output";
  hasIssues: boolean;
  warnings: string[];
  rejectedCitationIds: string[];
  unsupportedClaimsCount: number;
  totalClaimsCount: number;
  provider?: string | null;
  model?: string | null;
}

export interface ChatMessageError {
  message: string;
  status?: number;
  retryQuestion: string;
  documentId?: string | null;
  projectId?: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  attachments?: ChatAttachment[];
  feedback?: "up" | "down" | null;
  citations?: ChatCitation[];
  webSources?: ApiAgentWebCitation[];
  toolsUsed?: string[];
  toolTrace?: ApiAgentExecutionToolTrace[];
  grounding?: ChatGroundingInfo;
  provider?: string | null;
  model?: string | null;
  latencyMs?: number | null;
  totalTokens?: number | null;
  isStreaming?: boolean;
  error?: ChatMessageError;
}

export interface ChatConversationScope {
  documentId?: string | null;
  projectId?: string | null;
}

export interface ChatConversation {
  id: string;
  title: string;
  lastActivity: string;
  iconKey: "document" | "chat";
  messages: ChatMessage[];
  scope?: ChatConversationScope;
}

export interface PendingChatDispatch {
  dispatchId: string;
  conversationId: string;
  question: string;
  scope: ChatConversationScope;
  createdAt: number;
}

export interface NotificationItem {
  id: string;
  title: string;
  description: string;
  time: string;
  read: boolean;
}

export interface ToastMessage {
  id: string;
  title: string;
  description?: string;
  variant?: "default" | "success" | "warning" | "error";
  category?: "general" | "document_status" | "agent_report_completion";
}
