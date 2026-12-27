import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router";
import { api } from "../api/client";
import type {
  Citation,
  Coverage,
  DocumentKind,
  PassageOut,
  QuestionRun,
  RerankerName,
  SearchOut,
  SearchStrategy,
  Source,
  SourceList,
  Verification,
  Usage,
} from "../api/types";
import { AppFrame } from "../shell/Sidebar";
import { useAppContext } from "../shell/AppContext";
import { Badge, EmptyState, ErrorState, LoadingState } from "../components/States";
import { Icon } from "../components/Icon";
import { useResource, isAbortError } from "../lib/hooks";
import { LatestGate, IdempotencyKeeper } from "../lib/latest";
import {
  DOCUMENT_KINDS,
  RERANKERS,
  SEARCH_STRATEGIES,
  buildResearchBody,
  buildSearchBody,
  parseResearchFilters,
  researchFiltersToSearch,
  stableStringify,
  type ResearchFilters,
} from "../lib/filters";
import { markSpec } from "../lib/marks";
import { SourceMark } from "../components/Icon";
import { makeIdempotencyKey } from "../api/client";
import {
  costView,
  coverageSummary,
  errorLabel,
  excerpt,
  formatDateTime,
  formatLatency,
  formatNumber,
  kindLabel,
  outcomeLabel,
  runStatusLabel,
  titleParts,
  verificationLabel,
} from "../lib/format";
import { describeError } from "../lib/errors";
import { pollUntil, PollTimeoutError } from "../lib/poll";
import { isTerminalRun } from "../lib/format";

const TIMELINE_STEPS = ["queued", "retrieving", "answering", "ready"] as const;

function timelineIndex(status: string): number {
  if (status === "failed") return -1;
  return TIMELINE_STEPS.indexOf(status as (typeof TIMELINE_STEPS)[number]);
}

function runFiltersFromRun(run: QuestionRun): ResearchFilters {
  const kinds = Array.isArray(run.filters.kinds)
    ? (run.filters.kinds.filter((value): value is DocumentKind => DOCUMENT_KINDS.includes(value as DocumentKind)) as DocumentKind[])
    : [];
  return {
    kinds,
    strategy: run.strategy,
    reranker: run.reranker,
    top_k: run.top_k,
  };
}

function sourceIdsFromRun(run: QuestionRun): string[] {
  if (Array.isArray(run.filters.source_ids)) {
    return run.filters.source_ids.filter((value): value is string => typeof value === "string");
  }
  return [];
}

function SourcePanelBody({
  target,
}: {
  target:
    | { kind: "citation"; citation: Citation }
    | { kind: "chunk"; versionId: string; chunkId: string; quote?: string | null };
}) {
  const versionId = target.kind === "citation" ? target.citation.version_id : target.versionId;
  const chunkId = target.kind === "citation" ? target.citation.chunk_id : target.chunkId;
  const lost = target.kind === "citation" && target.citation.evidence_lost;
  const passage = useResource<PassageOut>(
    (signal) => (lost ? Promise.resolve(null as unknown as PassageOut) : api.getPassage(versionId, chunkId, signal)),
    [versionId, chunkId, lost],
  );

  if (lost) {
    return (
      <div className="source-panel-body">
        <EmptyState
          icon="file"
          title="Evidence deleted after this run"
          message="The cited source was deleted, so its quote and passage are no longer available"
        />
      </div>
    );
  }
  if (passage.loading && !passage.data) return <LoadingState label="Loading passage" rows={5} compact />;
  if (passage.error) return <ErrorState error={passage.error} onRetry={passage.reload} title="Passage could not be loaded" />;
  if (!passage.data) return null;
  const data = passage.data;
  const chunk = data.chunk;
  const chunkText = chunk.quote ?? "";
  const cited =
    target.kind === "citation"
      ? target.citation.quote ?? ""
      : target.quote ?? "";
  let start = -1;
  let end = -1;
  if (cited) {
    if (target.kind === "citation" && target.citation.char_start !== null && target.citation.char_end !== null) {
      const relStart = target.citation.char_start - chunk.char_start;
      const relEnd = target.citation.char_end - chunk.char_start;
      if (relStart >= 0 && relEnd <= chunkText.length && chunkText.slice(relStart, relEnd) === cited) {
        start = relStart;
        end = relEnd;
      }
    }
    if (start < 0) {
      const found = chunkText.indexOf(cited);
      if (found >= 0) {
        start = found;
        end = found + cited.length;
      }
    }
  }
  if (start < 0 && target.kind === "chunk") {
    start = 0;
    end = chunkText.length;
  }
  const before = start >= 0 ? chunkText.slice(0, start) : chunkText;
  const middle = start >= 0 ? chunkText.slice(start, end) : "";
  const after = start >= 0 ? chunkText.slice(end) : "";
  return (
    <div className="source-panel-body">
      <div className="source-panel-meta">
        <Badge tone="neutral">{kindLabel(data.kind)}</Badge>
        <span>Version {data.revision}</span>
        {chunk.page ? <span>Page {chunk.page}</span> : null}
        {chunk.heading ? <span data-ugc>{chunk.heading}</span> : null}
      </div>
      <h3 data-ugc>{data.source_title}</h3>
      <p className="meta-line">
        {data.version_title} · v{data.revision} · {data.parser_rev}
      </p>
      <div className="passage-block" data-ugc>
        {before}
        {middle ? <mark className="exact-highlight">{middle}</mark> : null}
        {after}
      </div>
      {data.neighbors.before?.quote ? (
        <div className="neighbor-block">
          <span className="label">Previous context</span>
          <p data-ugc>{data.neighbors.before.quote}</p>
        </div>
      ) : null}
      {data.neighbors.after?.quote ? (
        <div className="neighbor-block">
          <span className="label">Next context</span>
          <p data-ugc>{data.neighbors.after.quote}</p>
        </div>
      ) : null}
      {chunk.quote_omitted ? <p className="meta-note">The passage is longer than the display limit</p> : null}
    </div>
  );
}

function Timeline({ status }: { status: string }) {
  const index = timelineIndex(status);
  return (
    <ol className="timeline" aria-label="Run status timeline">
      {TIMELINE_STEPS.map((step, position) => {
        const done = index > position || (status === "ready" && position === TIMELINE_STEPS.length - 1);
        const active = index === position && status !== "ready";
        const failed = status === "failed";
        return (
          <li
            key={step}
            className={
              failed
                ? position === 0
                  ? "timeline-step timeline-step-failed"
                  : "timeline-step"
                : done
                  ? "timeline-step timeline-step-done"
                  : active
                    ? "timeline-step timeline-step-active"
                    : "timeline-step"
            }
          >
            <span className="timeline-dot" aria-hidden="true" />
            <span>{runStatusLabel(step)}</span>
          </li>
        );
      })}
    </ol>
  );
}

function RunMeta({
  usage,
  status,
  verification,
  modelCalls,
  validationAttempts,
  simulated,
}: {
  usage: Usage | null;
  status: string;
  verification: Verification;
  modelCalls: number;
  validationAttempts: number;
  simulated: boolean;
}) {
  const cost = costView(usage, status);
  return (
    <dl className="run-meta-grid">
      <div>
        <dt>Latency</dt>
        <dd>{formatLatency(usage?.latency_ms)}</dd>
      </div>
      <div>
        <dt>Cost</dt>
        <dd>
          {cost.text}
          {cost.note ? <span className="meta-note"> {cost.note}</span> : null}
        </dd>
      </div>
      <div>
        <dt>Model calls</dt>
        <dd>{formatNumber(modelCalls)}</dd>
      </div>
      <div>
        <dt>Validation attempts</dt>
        <dd>{formatNumber(validationAttempts)}</dd>
      </div>
      <div>
        <dt>Verification</dt>
        <dd>{verificationLabel(verification.status)}</dd>
      </div>
      <div>
        <dt>Semantic entailment</dt>
        <dd>{verification.semantic_entailment.replace("_", " ")}</dd>
      </div>
      <div>
        <dt>Citations live</dt>
        <dd>{formatNumber(verification.citations_live)}</dd>
      </div>
      <div>
        <dt>Citations lost</dt>
        <dd>{formatNumber(verification.citations_lost)}</dd>
      </div>
      <div>
        <dt>Provider</dt>
        <dd>{simulated ? "Simulated reference model" : usage?.provider ?? "—"}</dd>
      </div>
    </dl>
  );
}

function RetrievalExcerpts({
  searchData,
  searchError,
  searchLoading,
  onRetry,
  onOpenChunk,
}: {
  searchData: SearchOut | null;
  searchError: unknown;
  searchLoading: boolean;
  onRetry: () => void;
  onOpenChunk: (versionId: string, chunkId: string, quote: string | null) => void;
}) {
  if (searchLoading && !searchData) return <LoadingState label="Retrieving source excerpts" rows={4} compact />;
  if (searchError && !searchData) {
    return <ErrorState error={searchError} onRetry={onRetry} title="Retrieved excerpts could not be loaded" retryLabel="Retry search" />;
  }
  if (!searchData) return null;
  const candidates = searchData.candidates;
  return (
    <section className="retrieval-section" aria-labelledby="retrieval-heading">
      <div className="section-head">
        <h3 id="retrieval-heading">Retrieved excerpts</h3>
        <span className="section-meta">{coverageSummary(searchData.coverage as Coverage)}</span>
      </div>
      {candidates.length === 0 ? (
        <p className="muted">No matching passages were found for this question and filter set</p>
      ) : (
        <ol className="excerpt-list">
          {candidates.map((candidate) => {
            const spec = markSpec(candidate.source_title);
            return (
              <li key={candidate.chunk_id} className="excerpt-item">
                <div className="excerpt-mark" aria-hidden="true">
                  <SourceMark variant={spec.variant} color={spec.color} size={22} />
                </div>
                <div className="excerpt-main">
                  <div className="excerpt-head">
                    <span className="excerpt-source" data-ugc>
                      {candidate.source_title}
                    </span>
                    <span className="meta-note">
                      {kindLabel(candidate.kind)} · v{candidate.revision}
                      {candidate.page ? ` · page ${candidate.page}` : ""}
                      {candidate.heading ? ` · ${candidate.heading}` : ""}
                    </span>
                  </div>
                  <blockquote className="excerpt-quote" data-ugc>
                    {candidate.quote ?? "Passage text is longer than the display limit"}
                  </blockquote>
                  <button
                    type="button"
                    className="link-button"
                    onClick={() => onOpenChunk(candidate.version_id, candidate.chunk_id, candidate.quote)}
                  >
                    Open exact source
                  </button>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

export function ResearchPage() {
  const { spaceId = "" } = useParams();
  const [search, setSearch] = useSearchParams();
  const filters = useMemo(() => parseResearchFilters(search), [search]);
  const runId = search.get("run") ?? "";
  const citationId = search.get("citation") ?? "";
  const focusParam = search.get("focus") === "1";
  const { meta } = useAppContext();
  const liveMode = meta?.mode === "live";
  const questionPrivacyNote = liveMode
    ? "Live mode: when a model is configured, the question and retrieved source passages are sent from the server to that external model provider"
    : meta?.mode === "demo"
      ? "Demo mode: the question is sent only to this local API and is not stored in browser storage"
      : "Server mode is still loading; live mode can forward the question and retrieved passages to an external model provider";

  const [question, setQuestion] = useState("");
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [sourcePickerOpen, setSourcePickerOpen] = useState(false);
  const [sourceQuery, setSourceQuery] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [questionError, setQuestionError] = useState<unknown>(null);
  const [searchData, setSearchData] = useState<SearchOut | null>(null);
  const [searchError, setSearchError] = useState<unknown>(null);
  const [searchLoading, setSearchLoading] = useState(false);
  const [runData, setRunData] = useState<QuestionRun | null>(null);
  const [runLoading, setRunLoading] = useState(false);
  const [runError, setRunError] = useState<unknown>(null);
  const [stillProcessing, setStillProcessing] = useState(false);
  const [pollVersion, setPollVersion] = useState(0);
  const [chunkTarget, setChunkTarget] = useState<{ versionId: string; chunkId: string; quote: string | null } | null>(null);
  const [retryingRun, setRetryingRun] = useState(false);

  const keeper = useRef(new IdempotencyKeeper(makeIdempotencyKey));
  const submitGate = useRef(new LatestGate());
  const searchController = useRef<AbortController | null>(null);
  const spaceRef = useRef(spaceId);
  const questionRef = useRef<HTMLTextAreaElement>(null);
  const lastSearchRequest = useRef<{
    question: string;
    filters: ResearchFilters;
    sourceIds: string[];
  } | null>(null);

  const sources = useResource<SourceList>(
    (signal) => api.listSources(spaceId, { limit: 50, offset: 0 }, signal),
    [spaceId],
  );

  useEffect(() => {
    spaceRef.current = spaceId;
    submitGate.current.cancel();
    searchController.current?.abort();
    setQuestion("");
    setSourceIds([]);
    setSearchData(null);
    setSearchError(null);
    setQuestionError(null);
    setRunData(null);
    setRunError(null);
    setStillProcessing(false);
    setChunkTarget(null);
    lastSearchRequest.current = null;
    keeper.current.reset();
  }, [spaceId]);

  useEffect(() => {
    return () => {
      submitGate.current.cancel();
      searchController.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (focusParam) {
      questionRef.current?.focus();
    }
  }, [focusParam]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k") return;
      if (event.isComposing) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.closest("input, textarea, select, [contenteditable='true']") || target.closest("dialog[open]"))) return;
      event.preventDefault();
      questionRef.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!runId) {
      setRunData(null);
      setRunLoading(false);
      setRunError(null);
      setStillProcessing(false);
      return;
    }
    const controller = new AbortController();
    let cancelled = false;
    const activeSpace = spaceId;
    setRunData(null);
    setRunLoading(true);
    setRunError(null);
    setStillProcessing(false);
    const load = async () => {
      try {
        const initial = await api.getRun(runId, controller.signal);
        if (cancelled || spaceRef.current !== activeSpace) return;
        setRunData(initial);
        setRunLoading(false);
        if (!question.trim()) setQuestion(initial.question);
        if (!isTerminalRun(initial)) {
          const final = await pollUntil({
            fetch: (signal) => api.getRun(runId, signal),
            isTerminal: (value) => isTerminalRun(value),
            signal: controller.signal,
            onUpdate: (value) => {
              if (!cancelled && spaceRef.current === activeSpace) setRunData(value);
            },
            initialMs: 700,
            maxMs: 4000,
            timeoutMs: 180000,
          });
          if (!cancelled && spaceRef.current === activeSpace) setRunData(final);
        }
      } catch (error) {
        if (cancelled || isAbortError(error)) return;
        if (spaceRef.current !== activeSpace) return;
        if (error instanceof PollTimeoutError) {
          setStillProcessing(true);
          setRunLoading(false);
        } else {
          setRunLoading(false);
          setRunError(error);
        }
      }
    };
    void load();
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [runId, pollVersion, spaceId]);

  const updateQuery = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(search);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    setSearch(next, { replace: true });
  };

  const updateFilters = (nextFilters: ResearchFilters) => {
    const next = researchFiltersToSearch(nextFilters);
    for (const key of ["run", "citation", "focus"]) {
      const value = search.get(key);
      if (value) next.set(key, value);
    }
    setSearch(next, { replace: true });
  };

  const executeSearch = async (
    queryText: string,
    requestFilters: ResearchFilters,
    requestSourceIds: string[],
    activeSpace: string,
    gateToken: number,
  ) => {
    searchController.current?.abort();
    const controller = new AbortController();
    searchController.current = controller;
    setSearchLoading(true);
    setSearchError(null);
    try {
      const result = await api.search(
        activeSpace,
        buildSearchBody(queryText, requestFilters, requestSourceIds, Math.min(10, Math.max(5, requestFilters.top_k))),
        controller.signal,
      );
      if (spaceRef.current !== activeSpace || !submitGate.current.isCurrent(gateToken)) return;
      setSearchData(result);
    } catch (error) {
      if (isAbortError(error)) return;
      if (spaceRef.current !== activeSpace || !submitGate.current.isCurrent(gateToken)) return;
      setSearchError(error);
    } finally {
      if (spaceRef.current === activeSpace && submitGate.current.isCurrent(gateToken)) setSearchLoading(false);
    }
  };

  const submitQuestion = async (explicit?: {
    questionText: string;
    requestFilters: ResearchFilters;
    requestSourceIds: string[];
    freshKey: boolean;
  }) => {
    const queryText = (explicit?.questionText ?? question).trim();
    const requestFilters = explicit?.requestFilters ?? filters;
    const requestSourceIds = explicit?.requestSourceIds ?? sourceIds;
    if (!queryText) {
      setFieldError("Enter a question");
      questionRef.current?.focus();
      return;
    }
    if (queryText.length > 2000) {
      setFieldError("Question must be 2000 characters or fewer");
      questionRef.current?.focus();
      return;
    }
    setFieldError(null);
    setQuestionError(null);
    setRunError(null);
    setStillProcessing(false);
    setChunkTarget(null);
    const activeSpace = spaceId;
    const gateToken = submitGate.current.start();
    const body = buildResearchBody(queryText, requestFilters, requestSourceIds);
    const bodySignature = stableStringify(body);
    const key = explicit?.freshKey
      ? (keeper.current.reset(), keeper.current.keyFor(bodySignature))
      : keeper.current.keyFor(bodySignature);
    lastSearchRequest.current = {
      question: queryText,
      filters: requestFilters,
      sourceIds: requestSourceIds,
    };
    setSubmitting(true);
    setRunLoading(true);
    const searchPromise = executeSearch(queryText, requestFilters, requestSourceIds, activeSpace, gateToken);
    try {
      const created = await api.askQuestion(activeSpace, body, key);
      if (spaceRef.current !== activeSpace || !submitGate.current.isCurrent(gateToken)) return;
      keeper.current.reset();
      setRunData(created);
      setRunLoading(false);
      const next = new URLSearchParams(search);
      next.set("run", created.run_id);
      next.delete("citation");
      next.delete("focus");
      setSearch(next, { replace: true });
    } catch (error) {
      if (spaceRef.current !== activeSpace || !submitGate.current.isCurrent(gateToken)) return;
      setRunLoading(false);
      setQuestionError(error);
    } finally {
      if (spaceRef.current === activeSpace) setSubmitting(false);
    }
    await searchPromise;
  };

  const retryGeneration = async () => {
    if (!runData) return;
    setRetryingRun(true);
    try {
      await submitQuestion({
        questionText: runData.question,
        requestFilters: runFiltersFromRun(runData),
        requestSourceIds: sourceIdsFromRun(runData),
        freshKey: true,
      });
    } finally {
      setRetryingRun(false);
    }
  };

  const retrySearch = () => {
    const last = lastSearchRequest.current;
    if (!last) return;
    const gateToken = submitGate.current.start();
    void executeSearch(last.question, last.filters, last.sourceIds, spaceId, gateToken);
  };

  useEffect(() => {
    if (!runData || runData.status !== "failed") return;
    if (searchData || searchError || searchLoading) return;
    const last = lastSearchRequest.current;
    if (last && last.question === runData.question) return;
    const request = {
      question: runData.question,
      filters: runFiltersFromRun(runData),
      sourceIds: sourceIdsFromRun(runData),
    };
    lastSearchRequest.current = request;
    const gateToken = submitGate.current.start();
    void executeSearch(request.question, request.filters, request.sourceIds, spaceId, gateToken);
  }, [runData, searchData, searchError, searchLoading, spaceId]);

  const sourceItems = sources.data?.items ?? [];
  const queryLower = sourceQuery.trim().toLowerCase();
  const filteredSources = sourceItems.filter((source: Source) => {
    if (!queryLower) return true;
    const parts = titleParts(source.title, source.current_version?.metadata);
    return (
      parts.primary.toLowerCase().includes(queryLower) ||
      (parts.secondary ?? "").toLowerCase().includes(queryLower) ||
      kindLabel(source.kind).toLowerCase().includes(queryLower)
    );
  });

  const citations = runData?.citations ?? [];
  const activeCitation: Citation | undefined = citationId
    ? citations.find((item) => item.citation_id === citationId)
    : undefined;
  const panelTarget = citationId
    ? activeCitation
      ? { kind: "citation" as const, citation: activeCitation }
      : null
    : chunkTarget
      ? { kind: "chunk" as const, ...chunkTarget }
      : null;

  useEffect(() => {
    if (chunkTarget && citationId) setChunkTarget(null);
  }, [citationId, chunkTarget]);

  const handleCitationClick = (citation: Citation) => {
    if (citation.evidence_lost) return;
    setChunkTarget(null);
    updateQuery({ citation: citation.citation_id });
  };

  const closePanel = () => {
    setChunkTarget(null);
    if (citationId) updateQuery({ citation: null });
  };

  useEffect(() => {
    if (!citationId && !chunkTarget) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("dialog[open]")) return;
      event.preventDefault();
      setChunkTarget(null);
      const next = new URLSearchParams(search);
      next.delete("citation");
      setSearch(next, { replace: true });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [citationId, chunkTarget, search, setSearch]);

  return (
    <AppFrame
      centerTitle="Research"
      breadcrumb={<span className="crumb-current">Research</span>}
      onRefresh={() => {
        if (runId) setPollVersion((value) => value + 1);
        retrySearch();
      }}
    >
      <div className={panelTarget ? "research-layout research-layout-panel" : "research-layout"}>
        <div className="research-main">
          <div className="page-head compact-head">
            <h1>Research</h1>
            <p className="page-lead">
              Ask a question across selected sources and read the exact cited lines beside the answer
            </p>
          </div>

          <form
            className="composer"
            onSubmit={(event) => {
              event.preventDefault();
              void submitQuestion();
            }}
            aria-label="Ask a research question"
          >
            <div className="field">
              <label htmlFor="research-question">Question</label>
              <textarea
                id="research-question"
                ref={questionRef}
                value={question}
                rows={3}
                maxLength={2000}
                placeholder="Where is RAG experience required and what in my work confirms it?"
                onChange={(event) => {
                  setQuestion(event.target.value);
                  setFieldError(null);
                }}
                aria-invalid={fieldError ? true : undefined}
                aria-describedby={fieldError ? "research-question-error" : undefined}
              />
              {fieldError ? (
                <div className="field-error" id="research-question-error" role="alert">
                  {fieldError}
                </div>
              ) : null}
            </div>
            <div className="composer-controls">
              <fieldset className="field chip-field">
                <legend>Kinds</legend>
                <div className="chip-row">
                  {DOCUMENT_KINDS.map((kind) => {
                    const active = filters.kinds.includes(kind);
                    return (
                      <button
                        key={kind}
                        type="button"
                        className={active ? "chip chip-active" : "chip"}
                        aria-pressed={active}
                        onClick={() =>
                          updateFilters({
                            ...filters,
                            kinds: active ? filters.kinds.filter((item) => item !== kind) : [...filters.kinds, kind],
                          })
                        }
                      >
                        {kindLabel(kind)}
                      </button>
                    );
                  })}
                </div>
              </fieldset>
              <div className="field">
                <label htmlFor="research-strategy">Strategy</label>
                <select
                  id="research-strategy"
                  value={filters.strategy}
                  onChange={(event) =>
                    updateFilters({ ...filters, strategy: event.target.value as SearchStrategy })
                  }
                >
                  {SEARCH_STRATEGIES.map((strategy) => (
                    <option key={strategy} value={strategy}>
                      {strategy}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="research-reranker">Reranker</label>
                <select
                  id="research-reranker"
                  value={filters.reranker}
                  onChange={(event) =>
                    updateFilters({ ...filters, reranker: event.target.value as RerankerName })
                  }
                >
                  {RERANKERS.map((reranker) => (
                    <option key={reranker} value={reranker}>
                      {reranker}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field field-narrow">
                <label htmlFor="research-top-k">Top K</label>
                <select
                  id="research-top-k"
                  value={filters.top_k}
                  onChange={(event) =>
                    updateFilters({ ...filters, top_k: Number.parseInt(event.target.value, 10) })
                  }
                >
                  {[1, 2, 3, 4, 5].map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="source-picker">
              <button
                type="button"
                className="source-picker-toggle"
                aria-expanded={sourcePickerOpen}
                aria-controls="source-picker-panel"
                onClick={() => setSourcePickerOpen((value) => !value)}
              >
                <Icon name={sourcePickerOpen ? "chevronDown" : "chevronRight"} size={14} />
                <span>Sources</span>
                <span className="meta-note">
                  {sourceIds.length > 0 ? `${sourceIds.length} selected` : "All allowed sources"}
                </span>
              </button>
              <div className={sourcePickerOpen ? "source-picker-panel source-picker-panel-open" : "source-picker-panel"} id="source-picker-panel">
                <div className="source-picker-inner">
                  <label className="sr-only" htmlFor="source-search">
                    Search sources
                  </label>
                  <input
                    id="source-search"
                    type="search"
                    value={sourceQuery}
                    placeholder="Search sources by title or kind"
                    onChange={(event) => setSourceQuery(event.target.value)}
                  />
                  {sources.loading && !sources.data ? (
                    <LoadingState label="Loading sources" rows={2} compact />
                  ) : sources.error ? (
                    <ErrorState error={sources.error} onRetry={sources.reload} title="Sources could not be loaded" />
                  ) : (
                    <div className="source-options">
                      {filteredSources.length === 0 ? (
                        <p className="muted">No sources match this search</p>
                      ) : (
                        filteredSources.map((source) => {
                          const parts = titleParts(source.title, source.current_version?.metadata);
                          const checked = sourceIds.includes(source.id);
                          return (
                            <label className="checkbox-row" key={source.id}>
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() =>
                                  setSourceIds((current) =>
                                    checked ? current.filter((item) => item !== source.id) : [...current, source.id],
                                  )
                                }
                              />
                              <span className="checkbox-label">
                                <span data-ugc>{parts.primary}</span>
                                <span className="meta-note">
                                  {kindLabel(source.kind)}
                                  {parts.secondary ? ` · ${parts.secondary}` : ""}
                                </span>
                              </span>
                            </label>
                          );
                        })
                      )}
                      {sources.data && sources.data.pagination.total > 50 ? (
                        <p className="meta-note">Showing the first 50 sources; the filter is capped at 50</p>
                      ) : null}
                    </div>
                  )}
                </div>
              </div>
              {sourceIds.length > 0 ? (
                <div className="selected-chips" aria-label="Selected sources">
                  {sourceIds.map((id) => {
                    const source = sourceItems.find((item) => item.id === id);
                    const parts = titleParts(source?.title, source?.current_version?.metadata);
                    return (
                      <button
                        key={id}
                        type="button"
                        className="chip chip-removable"
                        onClick={() => setSourceIds((current) => current.filter((item) => item !== id))}
                      >
                        <span data-ugc>{parts.primary}</span>
                        <Icon name="x" size={11} />
                      </button>
                    );
                  })}
                </div>
              ) : null}
            </div>

            <div className="composer-actions">
              <button type="submit" className="btn btn-primary" disabled={submitting}>
                <Icon name="search" size={15} />
                {submitting ? "Asking" : "Ask question"}
              </button>
              <span className={liveMode ? "meta-note meta-warning" : "meta-note"}>
                {questionPrivacyNote}
              </span>
            </div>
            {questionError ? (
              <div className="form-error" role="alert">
                <span>
                  {describeError(questionError).code === "model_unavailable"
                    ? "The answer model is not available. Retrieved excerpts remain available below"
                    : describeError(questionError).message}
                </span>
                <button type="button" className="btn btn-secondary btn-small" onClick={() => void submitQuestion()} disabled={submitting}>
                  Retry question
                </button>
              </div>
            ) : null}
          </form>

          {!runId && !submitting && !searchData && !questionError ? (
            <EmptyState
              icon="research"
              title="Ask a question grounded in your sources"
              message="Choose kinds or sources, then ask a question. Every answer opens its exact cited line beside the response"
              action={
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => {
                    setQuestion("Where is RAG experience required and what in my work confirms it?");
                    questionRef.current?.focus();
                  }}
                >
                  Use an example question
                </button>
              }
            />
          ) : null}

          {runLoading && !runData && runId ? <LoadingState label="Loading question run" rows={4} /> : null}
          {runError ? (
            <ErrorState
              error={runError}
              onRetry={() => setPollVersion((value) => value + 1)}
              title="Question run could not be loaded"
            />
          ) : null}

          {runData ? (
            <section className="answer-panel" aria-labelledby="answer-heading">
              <div className="answer-head">
                <div>
                  <div className="eyebrow-row">
                    <h2 id="answer-heading">{outcomeLabel(runData.outcome)}</h2>
                    <Badge
                      tone={
                        runData.status === "failed"
                          ? "danger"
                          : runData.status === "ready"
                            ? "success"
                            : "info"
                      }
                    >
                      {runStatusLabel(runData.status)}
                    </Badge>
                    {runData.simulated || runData.provider === "reference" ? (
                      <Badge tone="info">Simulated reference model</Badge>
                    ) : null}
                  </div>
                  <p className="meta-line" data-ugc>
                    {runData.question}
                  </p>
                </div>
                <span className="meta-note">Started {formatDateTime(runData.created_at)}</span>
              </div>
              <Timeline status={runData.status} />
              {stillProcessing ? (
                <div className="inline-alert inline-alert-caution" role="status">
                  <span>Still processing after three minutes. The run continues on the server</span>
                  <button type="button" className="btn btn-secondary btn-small" onClick={() => setPollVersion((value) => value + 1)}>
                    Refresh status
                  </button>
                </div>
              ) : null}
              {runData.status === "failed" ? (
                <div className="inline-alert inline-alert-danger" role="alert">
                  <strong>{errorLabel(runData.error_code, runData.reason)}</strong>
                  <span>
                    {runData.retryable
                      ? "No answer was generated. Retry creates a new run with a fresh request key"
                      : "No answer was generated for this run"}
                  </span>
                  <button type="button" className="btn btn-secondary btn-small" onClick={() => void retryGeneration()} disabled={retryingRun || submitting}>
                    <Icon name="refresh" size={14} />
                    {retryingRun ? "Starting" : "Retry generation"}
                  </button>
                </div>
              ) : null}

              {runData.status === "ready" ? (
                <>
                  <RunMeta
                    usage={runData.usage}
                    status={runData.status}
                    verification={runData.verification}
                    modelCalls={runData.model_call_count}
                    validationAttempts={runData.validation_attempts}
                    simulated={runData.simulated || runData.provider === "reference"}
                  />
                  <p className="coverage-line">{coverageSummary(runData.coverage)}</p>
                  {runData.outcome === "insufficient_evidence" ? (
                    <div className="inline-alert inline-alert-caution">
                      <strong>Insufficient evidence</strong>
                      <span>The sources do not support a grounded answer for this question</span>
                    </div>
                  ) : null}
                  {runData.claims.length > 0 ? (
                    <div className="claims-block">
                      <h3>Claims</h3>
                      <ol className="claim-list">
                        {runData.claims.map((claim) => (
                          <li key={claim.claim_id} className="claim-item">
                            <div className="claim-text" data-ugc>
                              {claim.text ?? "Evidence deleted after this run"}
                              <Badge
                                tone={
                                  claim.status === "cited"
                                    ? "success"
                                    : claim.evidence_lost
                                      ? "caution"
                                      : "neutral"
                                }
                              >
                                {claim.status.replaceAll("_", " ")}
                              </Badge>
                            </div>
                            <div className="citation-chips">
                              {claim.citation_ids.map((id) => {
                                const citation = runData.citations.find((item) => item.citation_id === id);
                                if (!citation) return null;
                                const citationNumber =
                                  runData.citations.findIndex((item) => item.citation_id === id) + 1;
                                if (citation.evidence_lost) {
                                  return (
                                    <span key={id} className="citation-chip citation-chip-disabled">
                                      Evidence deleted after this run
                                    </span>
                                  );
                                }
                                return (
                                  <button
                                    key={id}
                                    type="button"
                                    className={citationId === id ? "citation-chip citation-chip-active" : "citation-chip"}
                                    onClick={() => handleCitationClick(citation)}
                                  >
                                    Source {citationNumber} · v{citation.revision}
                                  </button>
                                );
                              })}
                            </div>
                          </li>
                        ))}
                      </ol>
                    </div>
                  ) : null}
                  {runData.missing_evidence.length > 0 ? (
                    <div className="missing-evidence">
                      <span className="label">Missing evidence</span>
                      <ul>
                        {runData.missing_evidence.map((item, index) => (
                          <li key={index} data-ugc>
                            {item}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                  {runData.citations.length > 0 ? (
                    <div className="citation-source-list">
                      <h3>Cited sources</h3>
                      <ul>
                        {runData.citations.map((citation, index) => (
                          <li key={citation.citation_id}>
                            {citation.evidence_lost ? (
                              <span className="muted">Evidence deleted after this run</span>
                            ) : (
                              <button
                                type="button"
                                className={citationId === citation.citation_id ? "citation-row-link citation-row-active" : "citation-row-link"}
                                onClick={() => handleCitationClick(citation)}
                              >
                                <span className="citation-kind">
                                  {index + 1} · {kindLabel(citation.kind)} v{citation.revision}
                                </span>
                                <span data-ugc>{excerpt(citation.quote ?? "", 150)}</span>
                                <span className="meta-note">
                                  {citation.page ? `page ${citation.page}` : citation.heading ?? "passage"}
                                </span>
                              </button>
                            )}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </>
              ) : null}
            </section>
          ) : null}

          <RetrievalExcerpts
            searchData={searchData}
            searchError={searchError}
            searchLoading={searchLoading}
            onRetry={retrySearch}
            onOpenChunk={(versionId, chunkId, quote) => {
              const next = new URLSearchParams(search);
              next.delete("citation");
              setSearch(next, { replace: true });
              setChunkTarget({ versionId, chunkId, quote });
            }}
          />
        </div>

        {panelTarget ? (
          <aside className="source-panel" aria-label="Exact source">
            <div className="source-panel-head">
              <div>
                <span className="label">Exact source</span>
                <p className="meta-line">Stored offsets and context</p>
              </div>
              <button type="button" className="icon-btn" onClick={closePanel} aria-label="Close source panel">
                <Icon name="x" size={16} />
              </button>
            </div>
            <SourcePanelBody target={panelTarget} />
          </aside>
        ) : null}
      </div>
    </AppFrame>
  );
}
