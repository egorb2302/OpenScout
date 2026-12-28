import type {
  AskOut,
  CareerLanguage,
  CareerPriority,
  CareerReport,
  CareerReportList,
  CareerWorkMode,
  CorpusList,
  DeleteResult,
  DemoDocument,
  DocumentKind,
  ErrorEnvelope,
  Job,
  Meta,
  PassageOut,
  QuestionRun,
  QuestionRunList,
  RerankerName,
  Requirement,
  SearchOut,
  SearchStrategy,
  SkillDetail,
  SourceDetail,
  SourceList,
  Version,
  Workspace,
  WorkspaceDeleteResult,
  WorkspaceList,
} from "./types";

export class ApiError extends Error {
  code: string;
  retryable: boolean;
  requestId: string;
  status: number;
  details: Array<{ loc: string; type: string; msg: string }>;

  constructor(input: {
    code: string;
    message: string;
    retryable: boolean;
    requestId?: string;
    status?: number;
    details?: Array<{ loc: string; type: string; msg: string }>;
  }) {
    super(input.message);
    this.name = "ApiError";
    this.code = input.code;
    this.retryable = input.retryable;
    this.requestId = input.requestId ?? "";
    this.status = input.status ?? 0;
    this.details = input.details ?? [];
  }
}

function isErrorEnvelope(value: unknown): value is ErrorEnvelope {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.code === "string" &&
    typeof candidate.message === "string" &&
    typeof candidate.retryable === "boolean"
  );
}

export async function parseErrorResponse(response: Response): Promise<ApiError> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    return new ApiError({
      code: "network_error",
      message: "The server returned an unreadable response",
      retryable: true,
      status: response.status,
    });
  }
  if (!isErrorEnvelope(payload)) {
    return new ApiError({
      code: "network_error",
      message: "The server returned an unexpected response",
      retryable: true,
      status: response.status,
    });
  }
  return new ApiError({
    code: payload.code,
    message: payload.message,
    retryable: payload.retryable,
    requestId: payload.request_id,
    status: response.status,
    details: Array.isArray(payload.details) ? payload.details : [],
  });
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  formData?: FormData;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { ...(options.headers ?? {}) };
  const init: RequestInit = {
    method: options.method ?? "GET",
    headers,
    signal: options.signal,
    credentials: "same-origin",
    cache: "no-store",
  };
  if (options.formData) {
    init.body = options.formData;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError({
      code: "network_error",
      message: "Cannot reach the server",
      retryable: true,
    });
  }
  if (!response.ok) throw await parseErrorResponse(response);
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError({
      code: "network_error",
      message: "The server returned an unreadable response",
      retryable: true,
      status: response.status,
    });
  }
}

function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

function enc(value: string): string {
  return encodeURIComponent(value);
}

export const api = {
  meta(signal?: AbortSignal): Promise<Meta> {
    return request<Meta>("/api/v1/meta", { signal });
  },
  listSpaces(limit = 50, offset = 0, signal?: AbortSignal): Promise<WorkspaceList> {
    return request<WorkspaceList>(`/api/v1/spaces${query({ limit, offset })}`, { signal });
  },
  getSpace(spaceId: string, signal?: AbortSignal): Promise<Workspace> {
    return request<Workspace>(`/api/v1/spaces/${enc(spaceId)}`, { signal });
  },
  createSpace(body: { title: string; template: "career_intelligence" | "custom" }): Promise<Workspace> {
    return request<Workspace>("/api/v1/spaces", { method: "POST", body });
  },
  deleteSpace(spaceId: string): Promise<WorkspaceDeleteResult> {
    return request<WorkspaceDeleteResult>(`/api/v1/spaces/${enc(spaceId)}`, { method: "DELETE" });
  },
  listSources(
    spaceId: string,
    params: {
      kind?: DocumentKind;
      include_archived?: boolean;
      include_deleted?: boolean;
      updated_order?: "asc" | "desc";
      archived_only?: boolean;
      hide_excluded?: boolean;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal,
  ): Promise<SourceList> {
    return request<SourceList>(`/api/v1/spaces/${enc(spaceId)}/sources${query(params)}`, { signal });
  },
  getSource(spaceId: string, sourceId: string, signal?: AbortSignal): Promise<SourceDetail> {
    return request<SourceDetail>(
      `/api/v1/spaces/${enc(spaceId)}/sources/${enc(sourceId)}${query({ versions_limit: 100 })}`,
      { signal },
    );
  },
  importText(
    spaceId: string,
    body: {
      kind: DocumentKind;
      title: string;
      content: string;
      source_uri?: string;
    },
    key: string,
  ): Promise<Job> {
    return request<Job>(`/api/v1/spaces/${enc(spaceId)}/sources`, {
      method: "POST",
      body,
      headers: { "Idempotency-Key": key },
    });
  },
  importFile(spaceId: string, form: FormData, key: string): Promise<Job> {
    return request<Job>(`/api/v1/spaces/${enc(spaceId)}/sources`, {
      method: "POST",
      formData: form,
      headers: { "Idempotency-Key": key },
    });
  },
  uploadVersion(spaceId: string, sourceId: string, form: FormData, key: string): Promise<Job> {
    return request<Job>(
      `/api/v1/spaces/${enc(spaceId)}/sources/${enc(sourceId)}/versions`,
      { method: "POST", formData: form, headers: { "Idempotency-Key": key } },
    );
  },
  getJob(jobId: string, signal?: AbortSignal): Promise<Job> {
    return request<Job>(`/api/v1/jobs/${enc(jobId)}`, { signal });
  },
  retryJob(jobId: string): Promise<Job> {
    return request<Job>(`/api/v1/jobs/${enc(jobId)}/retry`, { method: "POST" });
  },
  patchSource(
    spaceId: string,
    sourceId: string,
    body: { excluded?: boolean; archived?: boolean; title?: string; source_uri?: string | null },
  ): Promise<SourceDetail> {
    return request<SourceDetail>(`/api/v1/spaces/${enc(spaceId)}/sources/${enc(sourceId)}`, {
      method: "PATCH",
      body,
    });
  },
  deleteSource(spaceId: string, sourceId: string): Promise<DeleteResult> {
    return request<DeleteResult>(`/api/v1/spaces/${enc(spaceId)}/sources/${enc(sourceId)}`, {
      method: "DELETE",
    });
  },
  search(
    spaceId: string,
    body: {
      query: string;
      kinds?: DocumentKind[];
      source_ids?: string[];
      limit?: number;
      strategy?: SearchStrategy;
      reranker?: RerankerName;
    },
    signal?: AbortSignal,
  ): Promise<SearchOut> {
    return request<SearchOut>(`/api/v1/spaces/${enc(spaceId)}/search`, {
      method: "POST",
      body,
      signal,
    });
  },
  askQuestion(
    spaceId: string,
    body: {
      question: string;
      kinds?: DocumentKind[];
      source_ids?: string[];
      top_k?: number;
      strategy?: SearchStrategy;
      reranker?: RerankerName;
    },
    key: string,
  ): Promise<QuestionRun> {
    return request<QuestionRun>(`/api/v1/spaces/${enc(spaceId)}/questions`, {
      method: "POST",
      body,
      headers: { "Idempotency-Key": key },
    });
  },
  getRun(runId: string, signal?: AbortSignal): Promise<QuestionRun> {
    return request<QuestionRun>(`/api/v1/runs/${enc(runId)}`, { signal });
  },
  listRuns(spaceId: string, limit = 20, offset = 0, signal?: AbortSignal): Promise<QuestionRunList> {
    return request<QuestionRunList>(
      `/api/v1/spaces/${enc(spaceId)}/runs${query({ limit, offset })}`,
      { signal },
    );
  },
  getPassage(versionId: string, chunkId: string, signal?: AbortSignal): Promise<PassageOut> {
    return request<PassageOut>(
      `/api/v1/versions/${enc(versionId)}/passages/${enc(chunkId)}`,
      { signal },
    );
  },
  listReports(spaceId: string, limit = 50, offset = 0, signal?: AbortSignal): Promise<CareerReportList> {
    return request<CareerReportList>(
      `/api/v1/spaces/${enc(spaceId)}/career-reports${query({ limit, offset })}`,
      { signal },
    );
  },
  createReport(
    spaceId: string,
    body: {
      direction?: string;
      languages?: CareerLanguage[];
      work_modes?: CareerWorkMode[];
      posted_from?: string;
      posted_to?: string;
    },
    key: string,
  ): Promise<CareerReport> {
    return request<CareerReport>(`/api/v1/spaces/${enc(spaceId)}/career-reports`, {
      method: "POST",
      body,
      headers: { "Idempotency-Key": key },
    });
  },
  getReport(reportId: string, signal?: AbortSignal): Promise<CareerReport> {
    return request<CareerReport>(`/api/v1/reports/${enc(reportId)}`, { signal });
  },
  getSkillDetail(
    reportId: string,
    skillId: string,
    limit = 50,
    offset = 0,
    signal?: AbortSignal,
  ): Promise<SkillDetail> {
    return request<SkillDetail>(
      `/api/v1/reports/${enc(reportId)}/skills/${enc(skillId)}${query({ limit, offset })}`,
      { signal },
    );
  },
  patchRequirement(
    requirementId: string,
    body: { reviewer_value: CareerPriority; expected_version: number; expected_global_version: number | null },
  ): Promise<Requirement> {
    return request<Requirement>(`/api/v1/requirements/${enc(requirementId)}`, {
      method: "PATCH",
      body,
    });
  },
  async exportReport(reportId: string, signal?: AbortSignal): Promise<{ text: string; contentType: string }> {
    let response: Response;
    try {
      response = await fetch(`/api/v1/reports/${enc(reportId)}/export`, {
        signal,
        credentials: "same-origin",
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") throw error;
      throw new ApiError({
        code: "network_error",
        message: "Cannot reach the server",
        retryable: true,
      });
    }
    if (!response.ok) throw await parseErrorResponse(response);
    return { text: await response.text(), contentType: response.headers.get("content-type") ?? "" };
  },
  demoCorpus(
    params: { kind?: DocumentKind; limit?: number; offset?: number },
    signal?: AbortSignal,
  ): Promise<CorpusList> {
    return request<CorpusList>(`/api/v1/demo/corpus${query(params)}`, { signal });
  },
  demoDocument(versionId: string, signal?: AbortSignal): Promise<DemoDocument> {
    return request<DemoDocument>(`/api/v1/demo/corpus/${enc(versionId)}`, { signal });
  },
  askDemo(question: string): Promise<AskOut> {
    return request<AskOut>("/api/v1/ask", { method: "POST", body: { question } });
  },
};

export function makeIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `key-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function versionById(detail: SourceDetail | null, versionId: string): Version | undefined {
  return detail?.versions.find((item) => item.id === versionId);
}
