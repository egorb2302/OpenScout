export type Mode = "demo" | "live";
export type DocumentKind = "vacancy" | "resume" | "project" | "course" | "note";
export type SearchStrategy = "vector" | "lexical" | "hybrid";
export type RerankerName = "none" | "local-coverage-v1";
export type CareerLanguage = "en" | "ru" | "unspecified";
export type CareerWorkMode = "remote" | "hybrid" | "onsite" | "unspecified";
export type CareerPriority = "required" | "preferred" | "ambiguous";

export interface Pagination {
  limit: number;
  offset: number;
  total: number;
}

export interface CorpusCounts {
  total: number;
  sources: number;
  content_hashes: number;
  by_kind: Record<string, number>;
}

export interface CorpusSummary {
  corpus_revision: string;
  synthetic: true;
  origin: "synthetic";
  seeded: boolean;
  integrity: "ok" | "empty" | "mismatch";
  counts: CorpusCounts;
  expected_digest: string;
  actual_digest: string | null;
}

export interface Meta {
  mode: Mode;
  spec_revision: string;
  corpus_revision: string;
  demo_available: boolean;
  live_available: boolean;
  model_available: boolean;
  corpus: CorpusSummary;
  runtime: { active_demo_pulls: number; pull_started_count: number };
}

export interface Workspace {
  id: string;
  title: string;
  template: string;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceList {
  items: Workspace[];
  pagination: Pagination;
}

export interface WorkspaceDeleteResult {
  workspace_id: string;
  deleted_at: string;
  purged_sources: number;
  purged_versions: number;
  purged_contents: number;
  purged_question_runs: number;
  purged_career_reports: number;
}

export interface Version {
  id: string;
  source_id: string;
  revision: number;
  title: string;
  content_hash: string;
  parser_rev: string;
  metadata: Record<string, unknown>;
  corpus_revision: string | null;
  synthetic: boolean;
  origin: string;
  page_count: number;
  page_map: Record<string, unknown>;
  created_at: string;
}

export interface Job {
  job_id: string;
  source_id: string;
  operation: string;
  stage: string;
  error_code: string | null;
  reason: string | null;
  retryable: boolean;
  attempt: number;
  max_attempts: number;
  page_count: number | null;
  result_version_id: string | null;
  lease_until: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface Source {
  id: string;
  workspace_id: string;
  kind: DocumentKind;
  title: string | null;
  source_uri: string | null;
  slug: string | null;
  excluded: boolean;
  archived_at: string | null;
  deleted_at: string | null;
  current_version_id: string | null;
  current_version: Version | null;
  latest_job: Job | null;
  created_at: string;
  updated_at: string;
}

export interface SourceDetail extends Source {
  current_content: string | null;
  versions: Version[];
  versions_total: number;
}

export interface SourceList {
  items: Source[];
  pagination: Pagination;
}

export interface DeleteResult {
  source_id: string;
  deleted_at: string;
  already_deleted: boolean;
  purged_versions: number;
  purged_contents: number;
}

export interface Coverage {
  matched_sources: number;
  allowed_sources: number;
  searchable_sources: number;
  candidate_count: number;
  selected_passages: number;
  context_tokens: number;
  skipped: Record<string, number>;
  corpus_revision: string;
}

export interface Usage {
  provider: string;
  model_id: string;
  prompt_revision: string;
  schema_revision: string;
  latency_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_estimate: number | null;
  outcome: string;
}

export interface Verification {
  status: string;
  citations_live: number;
  citations_lost: number;
  semantic_entailment: "not_evaluated";
}

export interface RunCall {
  call_index: number;
  kind: string;
  status: string;
  outcome: string | null;
  error_code: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_estimate: number | null;
  reserved_cost_usd: number | null;
  latency_ms: number | null;
  validation_errors: string[];
}

export interface Claim {
  claim_id: string;
  position: number;
  text: string | null;
  status: string;
  citation_ids: string[];
  evidence_lost: boolean;
}

export interface Citation {
  citation_id: string;
  chunk_id: string;
  source_id: string;
  version_id: string;
  revision: number;
  kind: string;
  quote: string | null;
  char_start: number | null;
  char_end: number | null;
  page: number | null;
  heading: string | null;
  content_hash: string | null;
  evidence_lost: boolean;
}

export interface RetrievalConfig {
  [key: string]: unknown;
}

export interface QuestionRun {
  run_id: string;
  workspace_id: string;
  status: "queued" | "retrieving" | "answering" | "ready" | "failed";
  outcome: string | null;
  evidence_lost: boolean;
  error_code: string | null;
  reason: string | null;
  retryable: boolean;
  attempt: number;
  max_attempts: number;
  provider: string;
  simulated: boolean;
  model_id: string;
  question: string;
  filters: Record<string, unknown>;
  top_k: number;
  strategy: SearchStrategy;
  reranker: RerankerName;
  retrieval_config: RetrievalConfig;
  corpus_revision: string | null;
  candidate_ids: Array<Record<string, unknown>>;
  coverage: Coverage;
  usage: Usage | null;
  claims: Claim[];
  citations: Citation[];
  missing_evidence: string[];
  error_details: string[];
  model_call_count: number;
  validation_attempts: number;
  calls: RunCall[];
  verification: Verification;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface QuestionRunListItem {
  run_id: string;
  workspace_id: string;
  status: string;
  outcome: string | null;
  evidence_lost: boolean;
  error_code: string | null;
  reason: string | null;
  retryable: boolean;
  provider: string;
  simulated: boolean;
  model_id: string;
  question: string;
  filters: Record<string, unknown>;
  top_k: number;
  strategy: SearchStrategy;
  reranker: RerankerName;
  corpus_revision: string | null;
  usage: Usage | null;
  coverage: Coverage;
  model_call_count: number;
  validation_attempts: number;
  verification: Verification;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface QuestionRunList {
  items: QuestionRunListItem[];
  pagination: Pagination;
}

export interface SearchCandidate {
  chunk_id: string;
  source_id: string;
  version_id: string;
  generation_id: string;
  index_config_id: string;
  kind: string;
  source_title: string;
  revision: number;
  position: number;
  heading: string | null;
  page: number | null;
  char_start: number;
  char_end: number;
  token_count: number;
  quote: string | null;
  quote_omitted: boolean;
  content_hash: string;
  score: number;
  rank: number;
  diagnostics: Record<string, unknown>;
}

export interface SearchOut {
  workspace_id: string;
  query: string;
  filters: Record<string, unknown>;
  vector_space: Record<string, unknown> | null;
  retrieval_config: RetrievalConfig;
  strategy: SearchStrategy;
  reranker: RerankerName;
  candidates: SearchCandidate[];
  coverage: Coverage;
  corpus_revision: string;
  diagnostics: Record<string, unknown>;
}

export interface PassageChunk {
  chunk_id: string;
  position: number;
  heading: string | null;
  page: number | null;
  char_start: number;
  char_end: number;
  token_count: number;
  quote: string | null;
  quote_omitted: boolean;
  content_hash: string;
}

export interface PassageOut {
  version_id: string;
  source_id: string;
  workspace_id: string;
  kind: string;
  source_title: string;
  revision: number;
  version_title: string;
  parser_rev: string;
  content_hash: string;
  chunk: PassageChunk;
  neighbors: { before: PassageChunk | null; after: PassageChunk | null };
}

export interface ProfileEvidence {
  evidence_id: string;
  source_id: string;
  version_id: string;
  source_title: string | null;
  source_kind: string;
  classification: string;
  quote: string | null;
  char_start: number | null;
  char_end: number | null;
  page: number | null;
  heading: string | null;
  content_hash: string | null;
  evidence_lost: boolean;
}

export interface SkillMatrix {
  skill_id: string;
  skill_label: string;
  dictionary_rev: string;
  required_count: number;
  preferred_count: number;
  ambiguous_count: number;
  alternative_count: number;
  unresolved_count: number;
  conflict_count: number;
  required_share: number | null;
  preferred_share: number | null;
  ambiguous_share: number | null;
  profile_status: string;
  profile_evidence_count: number;
  learning_only_count: number;
  review_required_mentions: number;
  profile_evidence: ProfileEvidence[];
}

export interface CareerSample {
  matched_sources: number;
  matched_unique_documents: number;
  duplicates_removed: number;
  valid_unique_vacancies: number;
  unrecognized_unique_documents: number;
  lost_unique_vacancies: number;
  snapshot_valid_unique_vacancies: number;
  snapshot_unrecognized_unique_documents: number;
}

export interface RequirementEvidence {
  evidence_id: string;
  quote: string | null;
  char_start: number | null;
  char_end: number | null;
  match_char_start: number | null;
  match_char_end: number | null;
  page: number | null;
  heading: string | null;
  content_hash: string | null;
  priority: string;
  level: string;
  group_id: string | null;
  alternative_index: number | null;
  review_required: boolean;
  evidence_lost: boolean;
}

export interface Requirement {
  requirement_id: string;
  report_id: string;
  source_id: string;
  version_id: string;
  revision: number;
  skill_id: string;
  skill_label: string;
  dictionary_rev: string;
  extracted_priority: string | null;
  extracted_level: string;
  effective_priority: string | null;
  priority_conflict: boolean;
  conflict_priorities: string[];
  alternative_only: boolean;
  review_required: boolean;
  reviewer_value: string | null;
  expected_version: number;
  applied_override_version: number | null;
  latest_override_version: number | null;
  latest_reviewer_value: string | null;
  override_outdated: boolean;
  evidence_lost: boolean;
  role: string | null;
  employer: string | null;
  work_mode: string | null;
  language: string | null;
  posted_at: string | null;
  salary: { amount_min: number | null; amount_max: number | null; currency: string | null } | null;
  evidence: RequirementEvidence[];
}

export interface AlternativeGroup {
  group_id: string;
  source_id: string;
  version_id: string;
  revision: number;
  priority: string;
  skills: Array<{ skill_id: string; skill_label: string }>;
  evidence: RequirementEvidence[];
}

export interface Conflict {
  requirement_id: string;
  source_id: string;
  version_id: string;
  revision: number;
  skill_id: string;
  skill_label: string;
  extracted_priority: string | null;
  effective_priority: string | null;
  reviewer_value: string | null;
  expected_version: number;
  conflict_priorities: string[];
  evidence: RequirementEvidence[];
}

export interface UnrecognizedDocument {
  document_id: string;
  source_id: string;
  version_id: string;
  revision: number;
  reason: string | null;
  role: string | null;
  employer: string | null;
}

export interface Recommendation {
  skill_id: string;
  skill_label: string;
  criteria: {
    required_count: number;
    required_share: number | null;
    preferred_count: number;
    ambiguous_count: number;
    sample_n: number;
    profile_status: string;
    learning_only_count: number;
    conflict_count: number;
  };
}

export interface CareerReport {
  report_id: string;
  workspace_id: string;
  created_at: string;
  updated_at: string;
  filters: Record<string, unknown>;
  dictionary_rev: string;
  extractor_rev: string;
  schema_rev: string;
  profile_search_config: Record<string, unknown>;
  evidence_lost: boolean;
  evidence_lost_at: string | null;
  sample: CareerSample;
  versions: Array<{
    source_id: string;
    version_id: string;
    revision: number;
    content_hash: string | null;
    representative: boolean;
    evidence_lost: boolean;
  }>;
  unrecognized_documents: UnrecognizedDocument[];
  skills: SkillMatrix[];
  alternative_groups: AlternativeGroup[];
  conflicts: Conflict[];
  recommendations: Recommendation[];
}

export interface CareerReportListItem {
  report_id: string;
  workspace_id: string;
  created_at: string;
  updated_at: string;
  filters: Record<string, unknown>;
  dictionary_rev: string;
  extractor_rev: string;
  schema_rev: string;
  evidence_lost: boolean;
  evidence_lost_at: string | null;
  matched_sources: number;
  matched_unique_documents: number;
  duplicates_removed: number;
  valid_unique_vacancies: number;
  unrecognized_unique_documents: number;
}

export interface CareerReportList {
  items: CareerReportListItem[];
  pagination: Pagination;
}

export interface SkillDetail {
  report_id: string;
  workspace_id: string;
  created_at: string;
  skill: SkillMatrix;
  vacancies: Requirement[];
  pagination: Pagination;
  alternative_groups: AlternativeGroup[];
}

export interface DemoDocument {
  id: string;
  source_id: string;
  slug: string;
  kind: DocumentKind;
  revision: number;
  title: string;
  content: string;
  content_hash: string;
  metadata: Record<string, unknown>;
  corpus_revision: string;
  synthetic: boolean;
  origin: string;
}

export interface CorpusList extends CorpusSummary {
  items: DemoDocument[];
  pagination: Pagination;
}

export interface AskOut {
  synthetic: true;
  simulated: true;
  origin: "prerecorded";
  model_usage: null;
  fixture_revision: string;
  corpus_revision: string;
  fixture_id: string;
  outcome: string;
  answer: string;
  claims: Array<{
    claim: string;
    status: string;
    citation_version_ids: string[];
  }>;
  citations: Array<{
    version_id: string;
    source_id: string;
    revision: number;
    content_hash: string;
    quote: string;
    char_start: number;
    char_end: number;
  }>;
  missing_evidence: string[];
}

export interface ErrorEnvelope {
  code: string;
  message: string;
  retryable: boolean;
  request_id: string;
  details?: Array<{ loc: string; type: string; msg: string }> | null;
}
