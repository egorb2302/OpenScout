import type {
  CareerSample,
  Coverage,
  DocumentKind,
  Job,
  QuestionRun,
  QuestionRunListItem,
  Source,
  Usage,
} from "../api/types";

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return new Intl.NumberFormat().format(value);
}

export function formatShare(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const percent = value * 100;
  const rounded = Math.abs(percent - Math.round(percent)) < 0.05 ? Math.round(percent) : Math.round(percent * 10) / 10;
  return `${rounded}%`;
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" }).format(date);
}

export function formatLongDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric" }).format(date);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function formatIsoDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export interface CostView {
  text: string;
  note: string | null;
  simulatedZero: boolean;
  known: boolean;
}

const ACTIVE_RUN_STATUSES = new Set(["queued", "retrieving", "answering"]);

export function formatCostValue(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (value === 0) return "$0.00";
  if (value > 0 && value < 0.0001) return "<$0.0001";
  return `$${value.toFixed(4)}`;
}

export function runCallCostLabel(call: {
  status: string;
  outcome: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_estimate: number | null;
  reserved_cost_usd: number | null;
}): string {
  if (call.cost_estimate !== null) return formatCostValue(call.cost_estimate);
  if (call.outcome === "not_dispatched") return "Not dispatched";
  if (call.status === "reserved") {
    return call.reserved_cost_usd !== null
      ? `reserved ${formatCostValue(call.reserved_cost_usd)}`
      : "Awaiting usage";
  }
  if (
    call.outcome === "model_cost_unknown" ||
    call.input_tokens === null ||
    call.output_tokens === null
  ) {
    return "Provider usage not reported";
  }
  return call.reserved_cost_usd !== null
    ? `reserved ${formatCostValue(call.reserved_cost_usd)}`
    : "Tariff not configured";
}

function missingCostReason(usage: Usage): "usage" | "tariff" | "not_dispatched" {
  if (usage.outcome === "not_dispatched") return "not_dispatched";
  if (usage.outcome === "model_cost_limit_unverifiable") return "tariff";
  if (
    usage.outcome === "model_cost_unknown" ||
    usage.input_tokens === null ||
    usage.output_tokens === null
  ) {
    return "usage";
  }
  return "tariff";
}

export function costView(usage: Usage | null | undefined, status?: string): CostView {
  if (!usage) {
    const active = status === undefined || ACTIVE_RUN_STATUSES.has(status);
    return {
      text: "—",
      note: active ? "Not available yet" : "Ended without recorded usage",
      simulatedZero: false,
      known: false,
    };
  }
  if (usage.cost_estimate === null || usage.cost_estimate === undefined) {
    const reason = missingCostReason(usage);
    return {
      text: "—",
      note:
        reason === "not_dispatched"
          ? "Not dispatched"
          : reason === "usage"
            ? "Provider usage not reported"
            : "Tariff not configured",
      simulatedZero: false,
      known: false,
    };
  }
  if (usage.cost_estimate === 0) {
    return {
      text: "$0.00",
      note: usage.provider === "reference" ? "Simulated reference model" : null,
      simulatedZero: usage.provider === "reference",
      known: true,
    };
  }
  return {
    text: formatCostValue(usage.cost_estimate),
    note: null,
    simulatedZero: false,
    known: true,
  };
}

export function formatLatency(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (value < 1000) return `${Math.round(value)} ms`;
  return `${(value / 1000).toFixed(2)} s`;
}

export function formatHash(value: string | null | undefined, length = 10): string {
  if (!value) return "—";
  return value.length <= length ? value : value.slice(0, length);
}

export function pluralize(count: number, singular: string, plural?: string): string {
  if (count === 1) return singular;
  return plural ?? `${singular}s`;
}

export function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MiB`;
}

export function clampText(value: string, limit: number): string {
  if (value.length <= limit) return value;
  return `${value.slice(0, Math.max(0, limit - 1)).trimEnd()}…`;
}

export const KIND_LABELS: Record<DocumentKind, string> = {
  vacancy: "Vacancy",
  resume: "Resume",
  project: "Project",
  course: "Course",
  note: "Note",
};

export const KIND_PLURALS: Record<DocumentKind, string> = {
  vacancy: "Vacancies",
  resume: "Resumes",
  project: "Projects",
  course: "Courses",
  note: "Notes",
};

export function kindLabel(kind: string): string {
  return KIND_LABELS[kind as DocumentKind] ?? kind;
}

export function kindPlural(kind: string): string {
  return KIND_PLURALS[kind as DocumentKind] ?? kind;
}

export interface TitleParts {
  primary: string;
  secondary: string | null;
}

export function titleParts(title: string | null | undefined, metadata?: Record<string, unknown> | null): TitleParts {
  const meta = metadata ?? {};
  const role = typeof meta.role === "string" && meta.role.trim() ? meta.role.trim() : null;
  const employer = typeof meta.employer === "string" && meta.employer.trim() ? meta.employer.trim() : null;
  const raw = (title ?? "").trim();
  if (role && employer) return { primary: role, secondary: employer };
  if (raw) {
    const parts = raw.split(/\s+[—–|]\s+|\s+-\s+/).map((item) => item.trim()).filter(Boolean);
    if (parts.length >= 2) {
      return { primary: role ?? parts[0], secondary: employer ?? parts.slice(1).join(" · ") };
    }
    return { primary: role ?? raw, secondary: employer };
  }
  return { primary: role ?? "Untitled source", secondary: employer };
}

export interface SourceState {
  key: string;
  label: string;
  detail: string | null;
  errorCode: string | null;
  retryable: boolean;
  active: boolean;
}

export const JOB_STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  parsing: "Parsing",
  chunking: "Chunking",
  embedding: "Embedding",
  ready: "Ready",
  failed: "Failed",
  cancelled: "Cancelled",
};

export const ERROR_CODE_LABELS: Record<string, string> = {
  needs_ocr: "This PDF has no text layer. It needs recognition and was not indexed",
  invalid_pdf: "This PDF file is damaged and could not be read",
  pdf_encrypted: "This PDF is password protected",
  too_many_pages: "This PDF exceeds the 100 page limit",
  content_too_long: "The text exceeds the 300,000 character limit",
  file_too_large: "The file exceeds the 10 MiB limit",
  empty_content: "The file contains no readable text",
  invalid_text_encoding: "The text file is not valid UTF-8",
  invalid_text: "The text file could not be parsed",
  parse_timeout: "Parsing took too long",
  original_corrupt: "The original file failed its integrity check",
  original_missing: "The original file is missing",
  version_conflict: "A newer version was published before this job finished",
  source_archived: "The source is archived",
  source_deleted: "The source was deleted",
  internal_error: "The server failed while processing this source",
  attempts_exhausted: "All retry attempts are used",
  model_unavailable: "The answer model is not available",
  model_timeout: "The answer model timed out",
  model_rejected: "The answer model rejected the request",
  model_config_changed: "The model configuration changed after the question was queued",
  run_timeout: "The question run timed out",
  model_cost_limit_exceeded: "The model cost limit was exceeded",
  model_cost_unknown: "The model cost could not be verified",
  model_call_ambiguous: "A model call did not finish and cannot be retried safely",
  live_unavailable: "Live model integration is not available",
  demo_mode_required: "This endpoint is available only in demo mode",
  demo_workspace_read_only: "The demo workspace is read-only",
  demo_corpus_unavailable: "The demo corpus is unavailable",
  demo_fixture_not_found: "No pre-recorded answer exists for this question in demo mode",
  workspace_not_found: "Workspace not found",
  source_not_found: "Source not found",
  job_not_found: "Job not found",
  job_not_retryable: "This job cannot be retried",
  run_not_found: "Run not found",
  requirement_version_conflict: "This requirement changed since you loaded it. The detail was refreshed",
  requirement_evidence_lost: "Evidence for this requirement was deleted",
  idempotency_conflict: "The request body changed for the same request key",
  validation_error: "Check the highlighted fields",
  network_error: "Cannot reach the server",
  not_found: "Resource not found",
  not_ready: "The service is not ready",
  method_not_allowed: "This method is not allowed",
  payload_too_large: "The request is too large",
  revision_conflict: "A newer revision exists. Reload and try again",
  passage_not_found: "Passage not found",
  report_not_found: "Report not found",
  skill_not_found: "Skill not found",
};

export function errorLabel(code: string | null | undefined, fallback?: string | null): string {
  if (code && ERROR_CODE_LABELS[code]) return ERROR_CODE_LABELS[code];
  if (fallback && fallback.trim()) return fallback;
  return "The request failed";
}

export function sourceState(source: Source, nowIgnored?: boolean): SourceState {
  void nowIgnored;
  if (source.deleted_at) {
    return {
      key: "deleted",
      label: "Deleted",
      detail: `Deleted ${formatDateTime(source.deleted_at)}`,
      errorCode: null,
      retryable: false,
      active: false,
    };
  }
  const job = source.latest_job;
  if (job) {
    if (job.stage === "failed") {
      return {
        key: "failed",
        label: "Failed",
        detail: errorLabel(job.error_code, job.reason),
        errorCode: job.error_code,
        retryable: job.retryable,
        active: false,
      };
    }
    if (job.stage === "ready") {
      return {
        key: "ready",
        label: "Ready",
        detail: null,
        errorCode: null,
        retryable: false,
        active: false,
      };
    }
    if (job.stage === "cancelled") {
      return {
        key: "cancelled",
        label: "Cancelled",
        detail: job.reason ?? "Processing was cancelled",
        errorCode: job.error_code,
        retryable: false,
        active: false,
      };
    }
    return {
      key: job.stage,
      label: JOB_STAGE_LABELS[job.stage] ?? job.stage,
      detail: null,
      errorCode: null,
      retryable: false,
      active: true,
    };
  }
  if (source.current_version) {
    return {
      key: "ready",
      label: "Ready",
      detail: null,
      errorCode: null,
      retryable: false,
      active: false,
    };
  }
  return {
    key: "queued",
    label: "Queued",
    detail: null,
    errorCode: null,
    retryable: false,
    active: true,
  };
}

export function isTerminalJob(job: Job): boolean {
  return job.stage === "ready" || job.stage === "failed" || job.stage === "cancelled";
}

export function isTerminalRun(run: QuestionRun | QuestionRunListItem): boolean {
  return run.status === "ready" || run.status === "failed";
}

export function priorityLabel(value: string | null | undefined): string {
  if (value === "required") return "Required";
  if (value === "preferred") return "Preferred";
  if (value === "ambiguous") return "Ambiguous";
  return "Not set";
}

export function classificationLabel(value: string): string {
  switch (value) {
    case "learning_only":
      return "Course only";
    case "resume_experience":
      return "Resume experience";
    case "project_practice":
      return "Project practice";
    case "negative":
      return "Not claimed";
    case "intention":
      return "Intention only";
    case "unclassified":
      return "Unclassified";
    default:
      return value;
  }
}

export function profileStatusLabel(value: string): string {
  if (value === "confirmed") return "Confirmed";
  return "Not confirmed";
}

export function verificationLabel(status: string): string {
  switch (status) {
    case "verified":
      return "Citations verified";
    case "partially_lost":
      return "Partially lost";
    case "lost":
      return "Evidence lost";
    case "no_citations":
      return "No citations";
    case "not_available":
      return "Not available";
    default:
      return status;
  }
}

export function runStatusLabel(status: string): string {
  switch (status) {
    case "queued":
      return "Queued";
    case "retrieving":
      return "Retrieving";
    case "answering":
      return "Answering";
    case "ready":
      return "Ready";
    case "failed":
      return "Failed";
    default:
      return status;
  }
}

export function outcomeLabel(outcome: string | null | undefined): string {
  if (outcome === "answered") return "Answered";
  if (outcome === "insufficient_evidence") return "Insufficient evidence";
  return "—";
}

export function headlineForRun(item: QuestionRun | QuestionRunListItem): string {
  if (item.status === "ready") {
    if (item.outcome === "answered") return "Answered from cited sources";
    if (item.outcome === "insufficient_evidence") return "Insufficient evidence";
    return "Run complete";
  }
  if (item.status === "failed") return errorLabel(item.error_code, item.reason);
  return runStatusLabel(item.status);
}

export function sampleSummary(
  sample: CareerSample,
): Array<{ label: string; value: number; note: string; unit: string }> {
  return [
    {
      label: "Matched sources",
      value: sample.matched_sources,
      note: "Allowed vacancy sources before deduplication",
      unit: "sources",
    },
    {
      label: "Unique documents",
      value: sample.matched_unique_documents,
      note: "Exact content duplicates merged",
      unit: "documents",
    },
    {
      label: "Duplicates removed",
      value: sample.duplicates_removed,
      note: "Copies excluded from the sample",
      unit: "duplicates",
    },
    {
      label: "Live N",
      value: sample.valid_unique_vacancies,
      note: "Validated unique vacancies in this report",
      unit: "vacancies",
    },
    {
      label: "Unrecognized",
      value: sample.unrecognized_unique_documents,
      note: "Unique documents whose requirements were not extracted",
      unit: "documents",
    },
    {
      label: "Lost",
      value: sample.lost_unique_vacancies,
      note: "Validated documents whose evidence was deleted",
      unit: "vacancies",
    },
  ];
}

export interface RunCostSummary {
  text: string;
  note: string;
}

export function runCostSummary(
  items: Array<{ usage: Usage | null; simulated: boolean; provider: string; status: string }>,
): RunCostSummary {
  const knownCosts = items
    .map((item) => item.usage?.cost_estimate)
    .filter((value): value is number => typeof value === "number");
  const knownCost = knownCosts.reduce((total, value) => total + value, 0);
  const pendingUsageCount = items.filter(
    (item) => !item.usage && ACTIVE_RUN_STATUSES.has(item.status),
  ).length;
  const finalNoUsageCount = items.filter(
    (item) => !item.usage && !ACTIVE_RUN_STATUSES.has(item.status),
  ).length;
  const unknownUsageCount = items.filter(
    (item) =>
      Boolean(item.usage) &&
      item.usage?.cost_estimate === null &&
      missingCostReason(item.usage as Usage) === "usage",
  ).length;
  const unknownTariffCount = items.filter(
    (item) =>
      Boolean(item.usage) &&
      item.usage?.cost_estimate === null &&
      missingCostReason(item.usage as Usage) === "tariff",
  ).length;
  const notDispatchedCount = items.filter(
    (item) =>
      Boolean(item.usage) &&
      item.usage?.cost_estimate === null &&
      missingCostReason(item.usage as Usage) === "not_dispatched",
  ).length;
  const simulatedZeroCount = items.filter(
    (item) =>
      (item.simulated || item.provider === "reference") &&
      typeof item.usage?.cost_estimate === "number" &&
      item.usage.cost_estimate === 0,
  ).length;
  const text = knownCosts.length === 0 ? "—" : formatCostValue(knownCost);
  if (knownCosts.length === 0) {
    const parts: string[] = [];
    if (pendingUsageCount > 0) {
      parts.push(
        pendingUsageCount === items.length
          ? "Not available yet"
          : `${pendingUsageCount} ${pluralize(pendingUsageCount, "run")} awaiting usage`,
      );
    }
    if (finalNoUsageCount > 0) {
      parts.push(`${finalNoUsageCount} ${pluralize(finalNoUsageCount, "run")} ended without recorded usage`);
    }
    if (notDispatchedCount > 0) {
      parts.push(
        notDispatchedCount === items.length
          ? "Not dispatched"
          : `${notDispatchedCount} ${pluralize(notDispatchedCount, "run")} not dispatched`,
      );
    }
    if (unknownUsageCount > 0) {
      parts.push(
        unknownUsageCount === items.length
          ? "Provider usage not reported"
          : `${unknownUsageCount} ${pluralize(unknownUsageCount, "run")} without provider usage`,
      );
    }
    if (unknownTariffCount > 0) {
      parts.push(
        unknownTariffCount === items.length
          ? "Tariff not configured"
          : `${unknownTariffCount} ${pluralize(unknownTariffCount, "run")} with tariff not configured`,
      );
    }
    return { text, note: parts.join(" · ") || "No completed runs" };
  }
  if (items.length > 0 && simulatedZeroCount === items.length) {
    return {
      text,
      note: `Simulated reference model · ${simulatedZeroCount} ${pluralize(simulatedZeroCount, "run")} at $0.00`,
    };
  }
  const parts: string[] = [];
  if (simulatedZeroCount > 0) {
    parts.push(`${simulatedZeroCount} simulated ${pluralize(simulatedZeroCount, "run")} at $0.00`);
  }
  if (pendingUsageCount > 0) {
    parts.push(`${pendingUsageCount} ${pluralize(pendingUsageCount, "run")} awaiting usage`);
  }
  if (finalNoUsageCount > 0) {
    parts.push(`${finalNoUsageCount} ${pluralize(finalNoUsageCount, "run")} ended without recorded usage`);
  }
  if (notDispatchedCount > 0) {
    parts.push(`${notDispatchedCount} ${pluralize(notDispatchedCount, "run")} not dispatched`);
  }
  if (unknownUsageCount > 0) {
    parts.push(`${unknownUsageCount} ${pluralize(unknownUsageCount, "run")} without provider usage`);
  }
  if (unknownTariffCount > 0) {
    parts.push(`${unknownTariffCount} ${pluralize(unknownTariffCount, "run")} with tariff not configured`);
  }
  return { text, note: parts.join(" · ") || "All runs on this page have a configured tariff" };
}

export function reportFilterSummary(filters: Record<string, unknown>): string[] {
  const parts: string[] = [];
  if (typeof filters.direction === "string" && filters.direction.trim()) {
    parts.push(`Direction: ${filters.direction.trim()}`);
  }
  if (Array.isArray(filters.languages) && filters.languages.length > 0) {
    parts.push(`Languages: ${filters.languages.join(", ")}`);
  }
  if (Array.isArray(filters.work_modes) && filters.work_modes.length > 0) {
    parts.push(`Work modes: ${filters.work_modes.join(", ")}`);
  }
  if (typeof filters.posted_from === "string" && filters.posted_from) {
    parts.push(`Posted from: ${filters.posted_from}`);
  }
  if (typeof filters.posted_to === "string" && filters.posted_to) {
    parts.push(`Posted to: ${filters.posted_to}`);
  }
  return parts.length > 0 ? parts : ["No filters applied"];
}

export function coverageSummary(coverage: Coverage | null | undefined): string {
  if (!coverage) return "No coverage data";
  const skipped = coverage.skipped ?? {};
  const skippedCount = Object.values(skipped).reduce((total, value) => total + (Number(value) || 0), 0);
  return `${formatNumber(coverage.allowed_sources)} allowed · ${formatNumber(coverage.searchable_sources)} searchable · ${formatNumber(coverage.candidate_count)} candidates · ${formatNumber(coverage.selected_passages)} passages${skippedCount > 0 ? ` · ${formatNumber(skippedCount)} skipped` : ""}`;
}

export function excerpt(value: string, limit = 160): string {
  const oneLine = value.replace(/\s+/g, " ").trim();
  return clampText(oneLine, limit);
}

export function safeFilenamePart(value: string): string {
  return value.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "");
}
