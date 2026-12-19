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
  status?: string;
  document_count?: number;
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
  sync_status?: string;
  intelligence_level?: string;
  last_synced_at?: string | null;
  last_synced_commit_sha?: string | null;
  last_sync_error_code?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiGitHubRepositoryListResponse {
  items: ApiGitHubRepository[];
  total: number;
}

export type GitHubSyncMode = "auto" | "incremental" | "force_full" | "force_refresh";

export type GitHubSyncScope =
  | "source_retrieval"
  | "tree_discovery"
  | "source_classification"
  | "full_pipeline"
  | "dependency_analysis"
  | "vulnerability_scan";

export interface ApiGitHubSyncTriggerRequest {
  mode?: GitHubSyncMode;
  scope?: GitHubSyncScope;
}

export interface ApiGitHubSyncJobResponse {
  id: string;
  repository_id: string;
  job_scope: string;
  sync_mode: string;
  status: string;
  cancel_requested: boolean;
  attempt_count: number;
  max_attempts: number;
  progress_phase: string | null;
  progress_total: number;
  progress_completed: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ApiGitHubRepositorySyncStatusResponse {
  repository_id: string;
  active_sync_id: string | null;
  sync_status: string;
  intelligence_level: string;
  is_accessible: boolean;
  last_synced_at: string | null;
  last_synced_commit_sha: string | null;
  last_synced_tree_sha: string | null;
  last_sync_error_code: string | null;
  sync_summary: Record<string, unknown>;
  active_job: ApiGitHubSyncJobResponse | null;
  latest_job: ApiGitHubSyncJobResponse | null;
}

export interface ApiGitHubRedactionFindingPublicItem {
  category: string;
  line: number;
  confidence: string;
}

export interface ApiGitHubFileClassificationSummary {
  classification_status: string;
  language: string | null;
  category: string;
  is_test: boolean;
  is_config: boolean;
  is_infrastructure: boolean;
  is_documentation: boolean;
  is_build: boolean;
  is_manifest: boolean;
  is_generated: boolean;
  detection_method: string;
  confidence: string;
}

export interface ApiGitHubRepositoryFileItem {
  id: string;
  path: string;
  git_mode: string;
  blob_sha: string | null;
  size_bytes: number;
  sanitized_size_bytes: number | null;
  is_binary: boolean;
  is_symlink: boolean;
  is_submodule: boolean;
  encoding: string | null;
  retrieval_status: string;
  redaction_status: string;
  skip_reason: string | null;
  error_code?: string | null;
  redactions_count: number;
  classification: ApiGitHubFileClassificationSummary | null;
}

export interface ApiGitHubRepositoryFileListResponse {
  repository_id: string;
  has_source_snapshot: boolean;
  sync_id: string | null;
  commit_sha: string | null;
  branch: string | null;
  sync_scope: string | null;
  classification_run_id: string | null;
  classifier_version: string | null;
  total: number;
  limit: number;
  offset: number;
  items: ApiGitHubRepositoryFileItem[];
}

export interface ApiGitHubTreeDirectoryItem {
  name: string;
  path: string;
  files_count: number;
  total_size_bytes: number;
  retrieved_files_count: number;
  redacted_files_count: number;
}

export interface ApiGitHubTreeFileItem {
  id: string;
  name: string;
  path: string;
  git_mode: string;
  blob_sha: string | null;
  size_bytes: number;
  sanitized_size_bytes: number | null;
  is_binary: boolean;
  is_symlink: boolean;
  is_submodule: boolean;
  retrieval_status: string;
  redaction_status: string;
  skip_reason: string | null;
  error_code?: string | null;
  redactions_count: number;
  classification: ApiGitHubFileClassificationSummary | null;
}

export interface ApiGitHubRepositoryTreeResponse {
  repository_id: string;
  has_source_snapshot: boolean;
  sync_id: string | null;
  commit_sha: string | null;
  branch: string | null;
  sync_scope: string | null;
  classification_run_id: string | null;
  classifier_version: string | null;
  dir_path: string;
  total_entries: number;
  directories: ApiGitHubTreeDirectoryItem[];
  files: ApiGitHubTreeFileItem[];
}

export interface ApiGitHubRepositoryFileDetailResponse {
  repository_id: string;
  sync_id: string;
  commit_sha: string;
  branch: string | null;
  classification_run_id: string | null;
  classifier_version: string | null;
  id: string;
  path: string;
  git_mode: string;
  blob_sha: string | null;
  size_bytes: number;
  sanitized_size_bytes: number | null;
  sanitized_sha256: string | null;
  is_binary: boolean;
  is_symlink: boolean;
  is_submodule: boolean;
  encoding: string | null;
  retrieval_status: string;
  redaction_status: string;
  skip_reason: string | null;
  error_code: string | null;
  has_sanitized_content: boolean;
  redactions_count: number;
  redaction_findings: ApiGitHubRedactionFindingPublicItem[];
  redaction_findings_truncated: boolean;
  classification: ApiGitHubFileClassificationSummary | null;
  processed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiGitHubRepositoryFileContentResponse {
  repository_id: string;
  sync_id: string;
  commit_sha: string;
  file_id: string;
  path: string;
  encoding: string | null;
  size_bytes: number;
  sanitized_size_bytes: number | null;
  sanitized_sha256: string | null;
  redaction_status: string;
  redactions_count: number;
  language: string | null;
  category: string | null;
  content: string;
  returned_bytes: number;
  truncated: boolean;
}

export interface ApiGitHubDependencySummaryResponse {
  analyzed: boolean;
  has_source_snapshot: boolean;
  repository_id: string;
  sync_id: string | null;
  commit_sha: string | null;
  branch: string | null;
  dependency_run_id: string | null;
  analyzer_version: string | null;
  status: string;
  has_lockfile_coverage: boolean;
  manifests_discovered_count: number;
  manifests_parsed_count: number;
  lockfiles_parsed_count: number;
  total_dependencies_count: number;
  direct_dependencies_count: number;
  transitive_dependencies_count: number;
  unknown_depth_dependencies_count: number;
  runtime_dependencies_count: number;
  dev_dependencies_count: number;
  resolved_dependencies_count: number;
  unresolved_dependencies_count: number;
  edges_count: number;
  ecosystems_detected: string[];
  ecosystem_breakdown: Record<string, number>;
  partial_reasons: string[];
  analyzed_at: string | null;
}

export interface ApiGitHubRepositoryDependencyItem {
  id: string;
  ecosystem: string;
  package_name: string;
  normalized_name: string;
  declared_requirement: string | null;
  resolved_version: string | null;
  version_source: string;
  dependency_depth: string;
  dependency_scope: string;
  relationship_source: string;
  manifest_file_id: string | null;
  lockfile_file_id: string | null;
  manifest_path: string | null;
  lockfile_path: string | null;
  extra_metadata: Record<string, unknown>;
}

export interface ApiGitHubRepositoryDependencyListResponse {
  repository_id: string;
  has_source_snapshot: boolean;
  analyzed: boolean;
  sync_id: string | null;
  commit_sha: string | null;
  branch: string | null;
  dependency_run_id: string | null;
  analyzer_version: string | null;
  total: number;
  limit: number;
  offset: number;
  items: ApiGitHubRepositoryDependencyItem[];
}

export interface ApiGitHubVulnerabilityScanTriggerRequest {
  force?: boolean;
  force_refresh?: boolean;
}

export interface ApiGitHubVulnerabilityReferenceItem {
  type: string;
  url: string;
}

export interface ApiGitHubVulnerabilityAffectedRangeEvent {
  introduced?: string;
  fixed?: string;
  last_affected?: string;
  limit?: string;
}

export interface ApiGitHubVulnerabilityAffectedRange {
  ecosystem?: string | null;
  package?: string | null;
  type?: string;
  events?: ApiGitHubVulnerabilityAffectedRangeEvent[];
}

export interface ApiGitHubVulnerabilityScanMeta {
  id: string;
  status: string;
  scanner_version: string;
  force_refresh: boolean;
  is_active: boolean;
  error_code: string | null;
  error_message: string | null;
  total_dependencies_count: number;
  eligible_exact_dependencies_count: number;
  skipped_dependencies_count: number;
  total_findings_count: number;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface ApiGitHubVulnerabilityFindingItem {
  id: string;
  scan_id: string;
  dependency_id: string;
  dependency_run_id: string;
  sync_id: string;
  commit_sha: string;
  ecosystem: string;
  package_name: string;
  normalized_name: string;
  resolved_version: string;
  version_source: string;
  dependency_depth: string | null;
  dependency_scope: string | null;
  manifest_path: string | null;
  lockfile_path: string | null;
  osv_id: string;
  aliases: string[];
  cve_ids: string[];
  ghsa_ids: string[];
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "UNKNOWN" | string;
  cvss_score: number | null;
  cvss_vector: string | null;
  cvss_type: string | null;
  summary: string | null;
  details: string | null;
  affected_ranges: ApiGitHubVulnerabilityAffectedRange[];
  fixed_versions: string[];
  references: ApiGitHubVulnerabilityReferenceItem[];
  published_at: string | null;
  modified_at: string | null;
  created_at: string;
}

export interface ApiGitHubVulnerabilityListResponse {
  repository_id: string;
  has_source_snapshot: boolean;
  has_dependency_run: boolean;
  scanned: boolean;
  sync_id: string | null;
  dependency_run_id: string | null;
  commit_sha: string | null;
  scan_id: string | null;
  scan_status: string | null;
  scanner_version: string | null;
  scan_started_at: string | null;
  scan_completed_at: string | null;
  latest_scan: ApiGitHubVulnerabilityScanMeta | null;
  total: number;
  limit: number;
  offset: number;
  items: ApiGitHubVulnerabilityFindingItem[];
}

export interface ApiGitHubVulnerabilitySeverityCounts {
  critical: number;
  high: number;
  medium: number;
  low: number;
  unknown: number;
}

export interface ApiGitHubVulnerabilitySummaryResponse {
  repository_id: string;
  has_source_snapshot: boolean;
  has_dependency_run: boolean;
  scanned: boolean;
  sync_id: string | null;
  dependency_run_id: string | null;
  commit_sha: string | null;
  scan_id: string | null;
  scan_status: string | null;
  scanner_version: string | null;
  scan_started_at: string | null;
  scan_completed_at: string | null;
  latest_scan: ApiGitHubVulnerabilityScanMeta | null;
  total_dependencies_count: number;
  eligible_exact_dependencies_count: number;
  unique_package_versions_count: number;
  scanned_package_versions_count: number;
  skipped_dependencies_count: number;
  cache_hits_count: number;
  osv_queries_executed_count: number;
  total_findings_count: number;
  severity_counts: ApiGitHubVulnerabilitySeverityCounts;
  skip_reason_counts: Record<string, number>;
  warnings: string[];
}

/* ========================================================================
   PHASE 2.1: KNOWLEDGE BASE WORKSPACE
   ======================================================================== */

export interface ApiDocumentChunk {
  id: string;
  document_id: string;
  project_id: string | null;
  chunk_index: number;
  content: string;
  page_numbers: number[];
  start_char: number;
  end_char: number;
  token_count_estimate: number;
  content_hash: string;
  created_at: string;
}

export interface ApiDocumentChunkList {
  items: ApiDocumentChunk[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiSemanticSearchRequest {
  query: string;
  limit?: number;
  document_id?: string | null;
  project_id?: string | null;
  score_threshold?: number | null;
}

export interface ApiSemanticSearchHit {
  chunk_id: string;
  document_id: string;
  document_name: string;
  file_type: string;
  project_id: string | null;
  chunk_index: number;
  content: string;
  score: number;
  page_numbers: number[];
  start_char: number;
  end_char: number;
  token_count_estimate: number;
}

export interface ApiSemanticSearchResponse {
  results: ApiSemanticSearchHit[];
  total: number;
  limit: number;
  model: string;
  dimensions: number;
}

export interface ApiKnowledgeBaseOverview {
  total_documents: number;
  indexed_documents: number;
  extracted_documents: number;
  processing_documents: number;
  failed_documents: number;
  total_chunks: number;
  embedded_chunks: number;
  total_jobs: number;
  queued_jobs: number;
  processing_jobs: number;
  completed_jobs: number;
  failed_jobs: number;
  last_indexed_at: string | null;
  last_extracted_at: string | null;
  embedding_enabled: boolean;
  embedding_provider: string;
  embedding_model: string;
  embedding_dimensions: number;
  embedding_batch_size: number;
  embedding_provider_configured: boolean;
  qdrant_status: string;
  qdrant_detail: string;
  collections_count: number | null;
  collection_name: string;
  collection_exists: boolean;
  collection_compatible: boolean | null;
  collection_points_count: number | null;
  collection_indexed_vectors_count: number | null;
  user_vectors_count: number | null;
}

export interface ApiKnowledgeBaseDocumentExtraction {
  document_id: string;
  original_filename: string;
  file_type: string;
  mime_type: string;
  file_size: number;
  project_id: string | null;
  processing_status: string;
  embedding_status: string;
  embedding_enabled: boolean;
  embedded_model: string | null;
  embedded_dimensions: number | null;
  embedded_at: string | null;
  embedding_error_code: string | null;
  created_at: string;
  updated_at: string;
  has_extraction: boolean;
  normalized_text: string | null;
  returned_chars: number;
  total_chars: number;
  truncated: boolean;
  page_count: number | null;
  word_count: number | null;
  char_count: number | null;
  chunks_count: number;
  embedded_chunks_count: number;
  source_metadata: Record<string, unknown>;
  latest_job: ApiProcessingJob | null;
  latest_embedding_job: ApiProcessingJob | null;
}

export interface ApiKnowledgeBaseJobItem {
  id: string;
  document_id: string;
  document_name: string;
  file_type: string;
  project_id: string | null;
  job_type: string;
  status: string;
  document_processing_status: string;
  document_embedding_status: string;
  chunks_count: number;
  attempt_count: number;
  max_attempts: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface ApiKnowledgeBaseJobList {
  items: ApiKnowledgeBaseJobItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiAiProviderSummary {
  id: string;
  display_name: string;
  configured: boolean;
  available: boolean;
  supported_capabilities: string[];
  notes: string | null;
}

export interface ApiAiProviderList {
  items: ApiAiProviderSummary[];
  total: number;
}

export interface ApiAiModelSummary {
  logical_id: string;
  provider: string;
  provider_model_id: string;
  display_name: string;
  capabilities: string[];
  context_window: number | null;
  enabled: boolean;
  suitable_tasks: string[];
  configured: boolean;
  metadata: Record<string, unknown>;
}

export interface ApiAiModelList {
  items: ApiAiModelSummary[];
  total: number;
}

export type AgentType =
  | "general"
  | "researcher"
  | "coder"
  | "summarizer"
  | "analysis"
  | "triage"
  | "report";

export type AgentToolKey =
  | "current_datetime"
  | "web_search"
  | "document_rag"
  | "semantic_search"
  | "project_context";

export type AgentExecutionStatus = "running" | "completed" | "failed" | "cancelled";

export interface ApiAgentToolDefinition {
  key: AgentToolKey;
  name: string;
  description: string;
  requires_project_or_docs: boolean;
}

export interface ApiAgentTemplate {
  template_key: string;
  name: string;
  agent_type: AgentType;
  description: string;
  system_prompt: string;
  enabled_tools: AgentToolKey[];
  temperature: number;
  max_output_tokens: number;
}

export interface ApiAgentTemplateList {
  items: ApiAgentTemplate[];
  tools: ApiAgentToolDefinition[];
  total: number;
}

export interface ApiAgent {
  id: string;
  owner_id: string;
  project_id: string | null;
  project_name: string | null;
  name: string;
  description: string | null;
  agent_type: AgentType | string;
  system_prompt: string;
  provider: string | null;
  model: string | null;
  temperature: number;
  max_output_tokens: number;
  enabled_tools: AgentToolKey[];
  is_enabled: boolean;
  template_key: string | null;
  execution_count: number;
  last_executed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiAgentList {
  items: ApiAgent[];
  total: number;
}

export interface ApiAgentCreatePayload {
  name: string;
  description?: string | null;
  agent_type: AgentType;
  system_prompt: string;
  provider?: string | null;
  model?: string | null;
  temperature?: number;
  max_output_tokens?: number;
  enabled_tools?: AgentToolKey[];
  is_enabled?: boolean;
  project_id?: string | null;
  template_key?: string | null;
}

export interface ApiAgentUpdatePayload {
  name?: string;
  description?: string | null;
  agent_type?: AgentType;
  system_prompt?: string;
  provider?: string | null;
  model?: string | null;
  temperature?: number;
  max_output_tokens?: number;
  enabled_tools?: AgentToolKey[];
  is_enabled?: boolean;
  project_id?: string | null;
}

export interface ApiAgentExecutePayload {
  task_input: string;
  project_id?: string | null;
  document_id?: string | null;
  execution_id?: string;
}

export interface ApiAgentExecutionToolTrace {
  tool: string;
  status: string;
  detail: string;
  duration_ms?: number;
}

export interface ApiAgentWebCitation {
  citation_id: string;
  title: string;
  url: string;
  snippet: string;
  published_at?: string | null;
  source_provider?: string | null;
}

export interface ApiAgentConversation {
  id: string;
  agent_id: string;
  owner_id: string;
  project_id: string | null;
  project_name: string | null;
  document_id: string | null;
  document_name: string | null;
  title: string;
  timezone: string;
  message_count: number;
  last_message_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiAgentConversationList {
  items: ApiAgentConversation[];
  total: number;
}

export interface ApiAgentMessage {
  id: string;
  conversation_id: string;
  owner_id: string;
  agent_id: string | null;
  execution_id: string | null;
  role: "user" | "assistant";
  content: string;
  status: "completed" | "failed" | "cancelled" | "streaming" | string;
  provider: string | null;
  model: string | null;
  logical_model: string | null;
  used_rag: boolean;
  grounding_status: string | null;
  tools_used: string[];
  tool_trace: ApiAgentExecutionToolTrace[];
  citations: ApiVerifiedCitation[];
  web_sources: ApiAgentWebCitation[];
  token_usage: {
    input_tokens?: number | null;
    output_tokens?: number | null;
    total_tokens?: number | null;
  };
  latency_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
}

export interface ApiAgentConversationDetail {
  conversation: ApiAgentConversation;
  messages: ApiAgentMessage[];
  total_messages: number;
}

export interface ApiAgentConversationTurnResponse {
  conversation: ApiAgentConversation;
  user_message: ApiAgentMessage;
  assistant_message: ApiAgentMessage;
  execution: ApiAgentExecution;
}

export interface ApiAgentConversationCreatePayload {
  title?: string | null;
  project_id?: string | null;
  document_id?: string | null;
  timezone?: string | null;
}

export interface ApiAgentConversationMessagePayload {
  content: string;
  project_id?: string | null;
  document_id?: string | null;
  timezone?: string | null;
  execution_id?: string;
}

export interface ApiAgentExecution {
  id: string;
  agent_id: string | null;
  owner_id: string;
  project_id: string | null;
  document_id: string | null;
  agent_name: string;
  agent_type: string;
  task_input: string;
  status: AgentExecutionStatus;
  provider: string | null;
  model: string | null;
  logical_model: string | null;
  used_rag: boolean;
  grounding_status: string | null;
  tools_used: string[];
  output_text: string | null;
  citations: ApiVerifiedCitation[];
  tool_trace: ApiAgentExecutionToolTrace[];
  token_usage: {
    input_tokens?: number | null;
    output_tokens?: number | null;
    total_tokens?: number | null;
  };
  latency_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  started_at: string;
  completed_at: string | null;
  created_at: string;
}

export interface ApiAgentExecutionList {
  items: ApiAgentExecution[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiAgentsDashboard {
  total_agents: number;
  active_agents: number;
  disabled_agents: number;
  total_executions: number;
  successful_executions: number;
  failed_executions: number;
  cancelled_executions: number;
  running_executions: number;
  available_providers: number;
  configured_providers: number;
  recent_executions: ApiAgentExecution[];
}

export type ReportCategory =
  | "document_summary"
  | "project_report"
  | "research_report"
  | "technical_report"
  | "general_ai";

export type ReportStatus = "generating" | "completed" | "failed";

export interface ApiReportCategoryMetadata {
  key: ReportCategory;
  label: string;
  description: string;
}

export interface ApiReport {
  id: string;
  owner_id: string;
  project_id: string | null;
  project_name: string | null;
  document_id: string | null;
  document_name: string | null;
  document_ids: string[];
  document_names: string[];
  title: string;
  category: ReportCategory | string;
  status: ReportStatus;
  instructions: string | null;
  content_markdown: string | null;
  citations: ApiVerifiedCitation[];
  used_rag: boolean;
  grounding_status: string | null;
  provider: string | null;
  model: string | null;
  logical_model: string | null;
  token_usage: {
    input_tokens?: number | null;
    output_tokens?: number | null;
    total_tokens?: number | null;
  };
  latency_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  generated_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiReportList {
  items: ApiReport[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiReportGeneratePayload {
  title: string;
  category: ReportCategory;
  project_id?: string | null;
  document_id?: string | null;
  document_ids?: string[];
  instructions?: string | null;
  provider?: string | null;
  model?: string | null;
}

export interface ApiReportUpdatePayload {
  title?: string;
  category?: ReportCategory;
  content_markdown?: string;
}

export interface ApiReportsDashboardCategoryCount {
  category: string;
  label: string;
  count: number;
}

export interface ApiReportsDashboard {
  total_reports: number;
  completed_reports: number;
  failed_reports: number;
  generating_reports: number;
  last_generated_at: string | null;
  by_category: ApiReportsDashboardCategoryCount[];
  categories: ApiReportCategoryMetadata[];
  recent_reports: ApiReport[];
}

export type TeamRole = "owner" | "admin" | "member";
export type InviteRole = "admin" | "member";
export type InvitationStatus =
  | "pending"
  | "accepted"
  | "revoked"
  | "rejected"
  | "expired";

export interface ApiTeamPermissionSummary {
  manage_team_settings: boolean;
  manage_members: boolean;
  can_invite_admin: boolean;
  can_assign_owner: boolean;
  manage_projects: boolean;
  access_shared_documents: boolean;
  use_ai_features: boolean;
}

export interface ApiTeamRoleMatrixItem {
  role: TeamRole;
  label: string;
  description: string;
  permissions: ApiTeamPermissionSummary;
}

export interface ApiTeamInfo {
  id: string;
  name: string;
  slug: string;
  created_at: string;
  updated_at: string;
  owner_names: string[];
  total_members: number;
  active_members: number;
  pending_invitations: number;
  current_user_role: TeamRole | string;
  permissions: ApiTeamPermissionSummary;
}

export interface ApiTeamSummaryOption {
  id: string;
  name: string;
  role: TeamRole | string;
}

export interface ApiTeamMember {
  id: string;
  user_id: string;
  full_name: string;
  email: string;
  role: TeamRole | string;
  status: string;
  is_active_account: boolean;
  joined_at: string;
  invited_by_name: string | null;
  is_current_user: boolean;
}

export interface ApiTeamInvitation {
  id: string;
  team_id: string;
  team_name: string;
  email: string;
  role: TeamRole | string;
  status: InvitationStatus | string;
  expires_at: string;
  resend_count: number;
  invited_by_name: string;
  created_at: string;
  responded_at: string | null;
  invitation_token: string | null;
  invitation_link_path: string | null;
  delivery_mode: "link_only";
}

export interface ApiIncomingInvitation {
  id: string;
  team_id: string;
  team_name: string;
  email: string;
  role: TeamRole | string;
  status: InvitationStatus | string;
  expires_at: string;
  invited_by_name: string;
  created_at: string;
}

export interface ApiTeamAuditLog {
  id: string;
  actor_name: string;
  action: string;
  target_email: string | null;
  target_name: string | null;
  detail: string;
  created_at: string;
}

export interface ApiTeamDashboard {
  team: ApiTeamInfo;
  available_teams: ApiTeamSummaryOption[];
  role_matrix: ApiTeamRoleMatrixItem[];
  members: ApiTeamMember[];
  invitations: ApiTeamInvitation[];
  incoming_invitations: ApiIncomingInvitation[];
  recent_activity: ApiTeamAuditLog[];
  email_delivery_configured: boolean;
}

export interface ApiUserPreferences {
  id: string;
  user_id: string;
  preferred_ai_provider: string | null;
  preferred_ai_model: string | null;
  theme_preference: "dark" | "light" | string;
  in_app_notifications_enabled: boolean;
  document_status_alerts: boolean;
  agent_completion_alerts: boolean;
  created_at: string;
  updated_at: string;
}

export interface ApiSettingsSystemInfo {
  app_name: string;
  app_version: string;
  environment: string;
  database_status: "connected" | "unavailable";
  embedding_enabled: boolean;
  email_delivery_configured: boolean;
  configured_providers_count: number;
  total_providers_count: number;
  providers: ApiAiProviderSummary[];
  models: ApiAiModelSummary[];
}

export interface ApiSettingsWorkspace {
  profile: ApiUser;
  preferences: ApiUserPreferences;
  system_info: ApiSettingsSystemInfo;
}

export interface ApiProfileUpdatePayload {
  full_name?: string;
  email?: string;
}

export interface ApiUserPreferencesUpdatePayload {
  preferred_ai_provider?: string | null;
  preferred_ai_model?: string | null;
  theme_preference?: "dark" | "light";
  in_app_notifications_enabled?: boolean;
  document_status_alerts?: boolean;
  agent_completion_alerts?: boolean;
}

export interface ApiPasswordChangePayload {
  current_password: string;
  new_password: string;
}

export type ChatScope = "general" | "project";

export interface ApiChatConversation {
  id: string;
  scope: ChatScope | string;
  owner_id: string;
  project_id: string | null;
  project_name: string | null;
  document_id: string | null;
  document_name: string | null;
  title: string;
  timezone: string;
  message_count: number;
  last_message_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApiChatConversationList {
  items: ApiChatConversation[];
  total: number;
}

export interface ApiChatMessage {
  id: string;
  conversation_id: string;
  owner_id: string;
  role: "user" | "assistant";
  content: string;
  status: "completed" | "failed" | "cancelled" | "streaming" | string;
  provider: string | null;
  model: string | null;
  logical_model: string | null;
  used_rag: boolean;
  grounding_status: string | null;
  tools_used: string[];
  tool_trace: ApiAgentExecutionToolTrace[];
  citations: ApiVerifiedCitation[];
  web_sources: ApiAgentWebCitation[];
  token_usage: {
    input_tokens?: number | null;
    output_tokens?: number | null;
    total_tokens?: number | null;
  };
  latency_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
}

export interface ApiChatConversationDetail {
  conversation: ApiChatConversation;
  messages: ApiChatMessage[];
  total_messages: number;
}

export interface ApiChatTurnResponse {
  conversation: ApiChatConversation;
  user_message: ApiChatMessage;
  assistant_message: ApiChatMessage;
}

export interface ApiChatConversationCreatePayload {
  scope: ChatScope;
  title?: string | null;
  project_id?: string | null;
  document_id?: string | null;
  timezone?: string | null;
}

export interface ApiChatConversationUpdatePayload {
  title: string;
}

export interface ApiChatMessageSendPayload {
  content: string;
  project_id?: string | null;
  document_id?: string | null;
  timezone?: string | null;
  provider?: string | null;
  model?: string | null;
  use_external_web_search?: boolean;
}
