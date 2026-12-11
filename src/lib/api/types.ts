export interface ApiUser {
  id: string;
  full_name: string;
  email: string;
  role: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ApiAuthSession {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: ApiUser;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface RegisterPayload {
  full_name: string;
  email: string;
  password: string;
}

export interface ApiProject {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  created_at: string;
  updated_at: string;
}

export interface ApiProjectList {
  items: ApiProject[];
  total: number;
}

export interface ProjectCreatePayload {
  name: string;
  description?: string | null;
}

export interface ProjectUpdatePayload {
  name?: string;
  description?: string | null;
}

export interface ApiDocument {
  id: string;
  filename: string;
  original_filename: string;
  file_type: string;
  mime_type: string;
  file_size: number;
  owner_id: string;
  project_id: string | null;
  processing_status: string;
  embedding_status?: string;
  embedded_model?: string | null;
  embedded_dimensions?: number | null;
  embedded_at?: string | null;
  embedding_error_code?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiDocumentList {
  items: ApiDocument[];
  total: number;
  embedding_enabled?: boolean;
}

export interface ApiProcessingJob {
  id: string;
  document_id: string;
  project_id: string | null;
  job_type: string;
  status: string;
  attempt_count: number;
  max_attempts: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface ApiDocumentProcessingStatus {
  document_id: string;
  processing_status: string;
  embedding_status: string;
  embedding_enabled: boolean;
  page_count: number | null;
  word_count: number | null;
  char_count: number | null;
  chunks_count: number;
  embedded_chunks_count: number;
  embedded_model: string | null;
  embedded_dimensions: number | null;
  embedded_at: string | null;
  embedding_error_code: string | null;
  source_metadata: Record<string, unknown>;
  latest_job: ApiProcessingJob | null;
  latest_embedding_job: ApiProcessingJob | null;
}

export interface DocumentListParams {
  project_id?: string;
  file_type?: string;
  search?: string;
  limit?: number;
  offset?: number;
}

export interface ApiHealth {
  status: "healthy" | "degraded";
  application: "ok";
  database: "connected" | "unavailable";
  version: string;
}

export type ApiGroundingStatus =
  | "grounded"
  | "partially_grounded"
  | "insufficient_evidence";

export type ApiCitationValidationStatus =
  | "valid"
  | "sanitized"
  | "insufficient_evidence"
  | "malformed_output";

export interface ApiVerifiedCitation {
  citation_id: string;
  document_id: string;
  document_name: string;
  file_type: string;
  project_id: string | null;
  chunk_id: string;
  chunk_index: number;
  page_numbers: number[];
  start_char: number;
  end_char: number;
  similarity_score: number;
  rerank_score: number | null;
  final_rank: number | null;
  reranking_method: string | null;
  reranking_model: string | null;
  reranking_status: string | null;
}

export interface ApiValidatedClaim {
  statement: string;
  verified_citation_ids: string[];
  rejected_citation_ids: string[];
  supported: boolean;
}

export interface ApiCitationValidationReport {
  status: ApiCitationValidationStatus;
  has_issues: boolean;
  verified_citation_ids: string[];
  rejected_citation_ids: string[];
  unsupported_claims_count: number;
  total_claims_count: number;
  warnings: string[];
  retry_attempted: boolean;
}

export interface ApiRAGUsageMetrics {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
}

export interface ApiRAGGenerationMetadata {
  provider: string | null;
  model: string | null;
  logical_model: string | null;
  request_id: string | null;
  latency_ms: number | null;
  finish_reason: string | null;
  usage: ApiRAGUsageMetrics;
}

export interface ApiContextBudgetReport {
  max_context_tokens: number;
  used_approximate_tokens: number;
  token_counting_method: string;
  truncated_by_budget: boolean;
  retrieved_candidates_count: number;
  included_chunks_count: number;
  excluded_chunks_count: number;
}

export interface ApiRerankingReport {
  enabled: boolean;
  status: string;
  method: string;
  model: string | null;
  candidate_limit: number;
  final_limit: number;
  batch_size: number;
  input_candidates_count: number;
  deduplicated_candidates_count: number;
  filtered_out_count: number;
  output_candidates_count: number;
  fallback_reason: string | null;
}

export interface RagAnswerRequestPayload {
  question: string;
  project_id?: string | null;
  document_id?: string | null;
  retrieval_limit?: number;
  rerank_enabled?: boolean;
  candidate_limit?: number;
  final_limit?: number;
  min_similarity_score?: number;
  max_context_tokens?: number;
  ordering?: "score_desc" | "document_grouped";
  provider?: string;
  model?: string;
  temperature?: number;
  max_output_tokens?: number;
}

export interface RagAnswerResponse {
  question: string;
  answer: string;
  insufficient_evidence: boolean;
  grounding_status: ApiGroundingStatus;
  model_self_reported_confidence: string | null;
  claims: ApiValidatedClaim[];
  verified_citations: ApiVerifiedCitation[];
  validation: ApiCitationValidationReport;
  generation: ApiRAGGenerationMetadata | null;
  budget: ApiContextBudgetReport;
  reranking: ApiRerankingReport | null;
}

export interface ApiGitHubOAuthStartResponse {
  authorize_url: string;
  expires_at: string;
  auth_provider: string;
}

export interface ApiGitHubConnection {
  connected: boolean;
  github_username: string | null;
  github_user_id: number | null;
  avatar_url: string | null;
  auth_provider: string | null;
  installation_id: number | null;
  permissions: Record<string, unknown>;
  connected_at: string | null;
  token_expires_at: string | null;
  reconnect_required: boolean;
  app_install_url: string | null;
}

export interface ApiGitHubRemoteRepositoryItem {
  github_repo_id: number;
  full_name: string;
  owner_login: string;
  name: string;
  description: string | null;
  html_url: string;
  default_branch: string;
  is_private: boolean;
  primary_language: string | null;
  visibility: string;
  already_imported: boolean;
}

export interface ApiGitHubRemoteRepositoryListResponse {
  items: ApiGitHubRemoteRepositoryItem[];
  page: number;
  per_page: number;
  total: number;
  has_next: boolean;
  installation_count: number;
}

export interface ApiGitHubRepository {
  id: string;
  github_repo_id: number;
  full_name: string;
  owner_login: string;
  name: string;
  description: string | null;
  html_url: string;
  default_branch: string;
  is_private: boolean;
  primary_language: string | null;
  visibility: string;
  is_accessible: boolean;
  created_at: string;
  updated_at: string;
}

export interface ApiGitHubRepositoryListResponse {
  items: ApiGitHubRepository[];
  total: number;
}
