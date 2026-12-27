import type { DocumentKind, RerankerName, SearchStrategy } from "../api/types";

export const DOCUMENT_KINDS: DocumentKind[] = ["vacancy", "resume", "project", "course", "note"];
export const SEARCH_STRATEGIES: SearchStrategy[] = ["hybrid", "vector", "lexical"];
export const RERANKERS: RerankerName[] = ["none", "local-coverage-v1"];

export interface ResearchFilters {
  kinds: DocumentKind[];
  strategy: SearchStrategy;
  reranker: RerankerName;
  top_k: number;
}

export function defaultResearchFilters(): ResearchFilters {
  return { kinds: [], strategy: "hybrid", reranker: "none", top_k: 5 };
}

function isKind(value: string): value is DocumentKind {
  return (DOCUMENT_KINDS as string[]).includes(value);
}

function isStrategy(value: string): value is SearchStrategy {
  return (SEARCH_STRATEGIES as string[]).includes(value);
}

function isReranker(value: string): value is RerankerName {
  return (RERANKERS as string[]).includes(value);
}

export function parseResearchFilters(search: URLSearchParams): ResearchFilters {
  const defaults = defaultResearchFilters();
  const kindsRaw = search.get("kind");
  const kinds = kindsRaw
    ? kindsRaw
        .split(",")
        .map((item) => item.trim())
        .filter(isKind)
    : [];
  const strategyRaw = search.get("strategy");
  const rerankerRaw = search.get("reranker");
  const topKRaw = Number.parseInt(search.get("top_k") ?? "", 10);
  return {
    kinds: Array.from(new Set(kinds)),
    strategy: strategyRaw && isStrategy(strategyRaw) ? strategyRaw : defaults.strategy,
    reranker: rerankerRaw && isReranker(rerankerRaw) ? rerankerRaw : defaults.reranker,
    top_k: Number.isFinite(topKRaw) && topKRaw >= 1 && topKRaw <= 5 ? topKRaw : defaults.top_k,
  };
}

export function researchFiltersToSearch(filters: ResearchFilters): URLSearchParams {
  const search = new URLSearchParams();
  if (filters.kinds.length > 0) search.set("kind", filters.kinds.join(","));
  if (filters.strategy !== "hybrid") search.set("strategy", filters.strategy);
  if (filters.reranker !== "none") search.set("reranker", filters.reranker);
  if (filters.top_k !== 5) search.set("top_k", String(filters.top_k));
  return search;
}

export interface ResearchRequestBody {
  question: string;
  kinds?: DocumentKind[];
  source_ids?: string[];
  top_k: number;
  strategy: SearchStrategy;
  reranker: RerankerName;
}

export function buildResearchBody(
  question: string,
  filters: ResearchFilters,
  sourceIds: string[],
): ResearchRequestBody {
  const body: ResearchRequestBody = {
    question,
    top_k: filters.top_k,
    strategy: filters.strategy,
    reranker: filters.reranker,
  };
  if (filters.kinds.length > 0) body.kinds = [...filters.kinds];
  if (sourceIds.length > 0) body.source_ids = [...sourceIds];
  return body;
}

export function buildSearchBody(
  question: string,
  filters: ResearchFilters,
  sourceIds: string[],
  limit: number,
): {
  query: string;
  kinds?: DocumentKind[];
  source_ids?: string[];
  limit: number;
  strategy: SearchStrategy;
  reranker: RerankerName;
} {
  const body: {
    query: string;
    kinds?: DocumentKind[];
    source_ids?: string[];
    limit: number;
    strategy: SearchStrategy;
    reranker: RerankerName;
  } = {
    query: question,
    limit,
    strategy: filters.strategy,
    reranker: filters.reranker,
  };
  if (filters.kinds.length > 0) body.kinds = [...filters.kinds];
  if (sourceIds.length > 0) body.source_ids = [...sourceIds];
  return body;
}

export function stableStringify(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => stableStringify(item)).join(",")}]`;
  const entries = Object.entries(value as Record<string, unknown>)
    .filter(([, item]) => item !== undefined)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, item]) => `${JSON.stringify(key)}:${stableStringify(item)}`);
  return `{${entries.join(",")}}`;
}
