import { Link, useParams, useSearchParams } from "react-router";
import { api } from "../api/client";
import type { QuestionRun, QuestionRunList } from "../api/types";
import { AppFrame } from "../shell/Sidebar";
import { Badge, EmptyState, ErrorState, LoadingState } from "../components/States";
import { Icon } from "../components/Icon";
import { useResource } from "../lib/hooks";
import {
  costView,
  coverageSummary,
  errorLabel,
  excerpt,
  formatDateTime,
  formatLatency,
  formatNumber,
  headlineForRun,
  outcomeLabel,
  pluralize,
  runStatusLabel,
  verificationLabel,
} from "../lib/format";

const PAGE_SIZE = 10;

function statusTone(status: string): "neutral" | "info" | "caution" | "danger" | "success" {
  if (status === "ready") return "success";
  if (status === "failed") return "danger";
  if (status === "queued") return "neutral";
  return "info";
}

function RunDetail({
  detail,
  spaceId,
  loading,
  error,
  reload,
}: {
  detail: QuestionRun | null;
  spaceId: string;
  loading: boolean;
  error: unknown;
  reload: () => void;
}) {
  if (loading && !detail) return <LoadingState label="Loading run detail" rows={5} />;
  if (error) return <ErrorState error={error} onRetry={reload} title="Run detail could not be loaded" />;
  if (!detail) {
    return (
      <EmptyState
        icon="runs"
        title="Select a run"
        message="Choose a row to inspect its claims, citations, model calls and verification"
      />
    );
  }
  const cost = costView(detail.usage);
  const citationsById = new Map(detail.citations.map((citation) => [citation.citation_id, citation]));
  const simulated = detail.simulated || detail.provider === "reference";
  return (
    <div className="run-detail">
      <div className="run-detail-head">
        <div>
          <div className="eyebrow-row">
            <Badge tone={statusTone(detail.status)}>{runStatusLabel(detail.status)}</Badge>
            {simulated ? <Badge tone="info">Simulated reference model</Badge> : null}
            <Badge tone={detail.status === "failed" ? "danger" : "neutral"}>{outcomeLabel(detail.outcome)}</Badge>
            {detail.evidence_lost ? <Badge tone="caution">Evidence lost</Badge> : null}
          </div>
          <h2 className="run-question">{detail.question}</h2>
          <div className="meta-line">
            {detail.provider} / {detail.model_id} · {detail.strategy} · {detail.reranker} · top {detail.top_k}
          </div>
        </div>
        <Link className="btn btn-secondary btn-small" to={`/spaces/${spaceId}/research?run=${detail.run_id}`}>
          <Icon name="research" size={14} />
          Open in Research
        </Link>
      </div>

      {detail.status === "failed" ? (
        <div className="inline-alert inline-alert-danger" role="alert">
          <strong>{errorLabel(detail.error_code, detail.reason)}</strong>
          <span>{detail.retryable ? "Retry creates a new run from Research" : "This failure cannot be retried automatically"}</span>
        </div>
      ) : null}

      <div className="detail-meta-grid">
        <div>
          <span className="label">Created</span>
          <span>{formatDateTime(detail.created_at)}</span>
        </div>
        <div>
          <span className="label">Completed</span>
          <span>{detail.completed_at ? formatDateTime(detail.completed_at) : "—"}</span>
        </div>
        <div>
          <span className="label">Latency</span>
          <span>{formatLatency(detail.usage?.latency_ms)}</span>
        </div>
        <div>
          <span className="label">Cost</span>
          <span>
            {cost.text}
            {cost.note ? <span className="meta-note"> {cost.note}</span> : null}
          </span>
        </div>
        <div>
          <span className="label">Model calls</span>
          <span>{formatNumber(detail.model_call_count)}</span>
        </div>
        <div>
          <span className="label">Validation attempts</span>
          <span>{formatNumber(detail.validation_attempts)}</span>
        </div>
        <div>
          <span className="label">Verification</span>
          <span>{verificationLabel(detail.verification.status)}</span>
        </div>
        <div>
          <span className="label">Semantic entailment</span>
          <span>{detail.verification.semantic_entailment.replace("_", " ")}</span>
        </div>
        <div>
          <span className="label">Citations live</span>
          <span>{formatNumber(detail.verification.citations_live)}</span>
        </div>
        <div>
          <span className="label">Citations lost</span>
          <span>{formatNumber(detail.verification.citations_lost)}</span>
        </div>
      </div>

      <p className="coverage-line">{coverageSummary(detail.coverage)}</p>

      <section className="detail-section">
        <h3>Claims and citations</h3>
        {detail.claims.length === 0 ? (
          <p className="muted">No claims were returned for this run</p>
        ) : (
          <ol className="claim-list">
            {detail.claims.map((claim) => (
              <li key={claim.claim_id} className="claim-item">
                <div className="claim-text">
                  {claim.text ?? "Evidence deleted after this run"}
                  <Badge tone={claim.status === "cited" ? "success" : claim.evidence_lost ? "caution" : "neutral"}>
                    {claim.status.replaceAll("_", " ")}
                  </Badge>
                </div>
                <div className="citation-chips">
                  {claim.citation_ids.map((citationId) => {
                    const citation = citationsById.get(citationId);
                    if (!citation) return null;
                    const citationNumber =
                      detail.citations.findIndex((item) => item.citation_id === citationId) + 1;
                    return (
                      <Link
                        key={citationId}
                        className="citation-chip"
                        to={`/spaces/${spaceId}/research?run=${detail.run_id}&citation=${citation.citation_id}`}
                      >
                        {citation.evidence_lost ? "Evidence deleted" : `Source ${citationNumber} · v${citation.revision}`}
                      </Link>
                    );
                  })}
                </div>
              </li>
            ))}
          </ol>
        )}
        {detail.missing_evidence.length > 0 ? (
          <div className="missing-evidence">
            <span className="label">Missing evidence</span>
            <ul>
              {detail.missing_evidence.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>

      <section className="detail-section">
        <h3>Calls</h3>
        {detail.calls.length === 0 ? (
          <p className="muted">No model calls were recorded</p>
        ) : (
          <div className="table-scroll">
            <table className="data-table compact-table">
              <thead>
                <tr>
                  <th scope="col">Call</th>
                  <th scope="col">Status</th>
                  <th scope="col">Outcome</th>
                  <th scope="col">Tokens in</th>
                  <th scope="col">Tokens out</th>
                  <th scope="col">Latency</th>
                  <th scope="col">Cost</th>
                </tr>
              </thead>
              <tbody>
                {detail.calls.map((call) => (
                  <tr key={call.call_index}>
                    <td>
                      {call.call_index} · {call.kind}
                    </td>
                    <td>{call.status}</td>
                    <td>{call.outcome ?? "—"}</td>
                    <td>{formatNumber(call.input_tokens)}</td>
                    <td>{formatNumber(call.output_tokens)}</td>
                    <td>{formatLatency(call.latency_ms)}</td>
                    <td>
                      {call.cost_estimate === null
                        ? call.reserved_cost_usd !== null
                          ? `reserved $${call.reserved_cost_usd.toFixed(4)}`
                          : "Tariff not configured"
                        : `$${call.cost_estimate.toFixed(4)}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="detail-section">
        <h3>Citations</h3>
        {detail.citations.length === 0 ? (
          <p className="muted">No citations were returned for this run</p>
        ) : (
          <ul className="citation-list">
            {detail.citations.map((citation) => (
              <li key={citation.citation_id}>
                {citation.evidence_lost ? (
                  <span className="muted">Evidence deleted after this run</span>
                ) : (
                  <Link
                    className="citation-row-link"
                    to={`/spaces/${spaceId}/research?run=${detail.run_id}&citation=${citation.citation_id}`}
                  >
                    <span className="citation-kind">{citation.kind}</span>
                    <span>{excerpt(citation.quote ?? "", 140)}</span>
                    <span className="meta-note">
                      v{citation.revision}
                      {citation.page ? ` · page ${citation.page}` : ""}
                    </span>
                  </Link>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

export function RunsPage() {
  const { spaceId = "" } = useParams();
  const [search, setSearch] = useSearchParams();
  const offset = Math.max(0, Number.parseInt(search.get("offset") ?? "0", 10) || 0);
  const selectedRunId = search.get("run") ?? "";

  const list = useResource<QuestionRunList>(
    (signal) => api.listRuns(spaceId, PAGE_SIZE, offset, signal),
    [spaceId, offset],
  );
  const detail = useResource<QuestionRun>(
    (signal) =>
      selectedRunId ? api.getRun(selectedRunId, signal) : Promise.resolve(null as unknown as QuestionRun),
    [selectedRunId],
  );

  const update = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(search);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    setSearch(next, { replace: true });
  };

  const items = list.data?.items ?? [];
  const total = list.data?.pagination.total ?? 0;
  const readyCount = items.filter((item) => item.status === "ready").length;
  const failedCount = items.filter((item) => item.status === "failed").length;
  const activeCount = items.filter((item) => item.status === "queued" || item.status === "retrieving" || item.status === "answering").length;
  const knownCosts = items
    .map((item) => item.usage?.cost_estimate)
    .filter((value): value is number => typeof value === "number");
  const unknownCostCount = items.filter((item) => !item.usage || item.usage.cost_estimate === null).length;
  const knownCost = knownCosts.reduce((totalCost, value) => totalCost + value, 0);
  const simulatedCostCount = items.filter(
    (item) =>
      (item.simulated || item.provider === "reference") &&
      typeof item.usage?.cost_estimate === "number" &&
      item.usage.cost_estimate === 0,
  ).length;
  const allSimulatedZero = items.length > 0 && simulatedCostCount === items.length;
  const costNote =
    knownCosts.length === 0
      ? unknownCostCount > 0
        ? "Tariff not configured"
        : "No completed runs"
      : allSimulatedZero
        ? `Simulated reference model · ${simulatedCostCount} ${pluralize(simulatedCostCount, "run")} at $0.00`
        : [
            simulatedCostCount > 0
              ? `${simulatedCostCount} simulated ${pluralize(simulatedCostCount, "run")} at $0.00`
              : null,
            unknownCostCount > 0
              ? `${unknownCostCount} ${pluralize(unknownCostCount, "run")} with unknown cost`
              : null,
          ]
            .filter(Boolean)
            .join(" · ") || "All runs on this page have a configured tariff";
  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + PAGE_SIZE, total);

  const centerTitle = "Runs";
  return (
    <AppFrame
      centerTitle={centerTitle}
      breadcrumb={<span className="crumb-current">Runs and quality</span>}
      onRefresh={() => {
        list.reload();
        if (selectedRunId) detail.reload();
      }}
    >
      <div className="page-shell">
        <div className="page-column wide">
          <div className="page-head">
            <h1>Runs and quality</h1>
            <p className="page-lead">
              Every question run with its provider, coverage, latency, cost and citation verification. Model quality is not scored here
            </p>
          </div>

          {list.loading && !list.data ? (
            <LoadingState label="Loading run history" rows={5} />
          ) : list.error ? (
            <ErrorState error={list.error} onRetry={list.reload} title="Run history could not be loaded" />
          ) : total === 0 ? (
            <EmptyState
              icon="runs"
              title="No question runs yet"
              message="Ask a question in Research and its run will appear here with citations and timing"
              action={
                <Link className="btn btn-primary" to={`/spaces/${spaceId}/research`}>
                  <Icon name="research" size={15} />
                  Go to Research
                </Link>
              }
            />
          ) : (
            <>
              <section className="summary-strip" aria-label="Page summary">
                <div className="summary-cell">
                  <span className="label">Runs on this page</span>
                  <span className="summary-value">
                    {items.length === 0 ? "0 runs" : formatNumber(items.length)}
                  </span>
                </div>
                <div className="summary-cell">
                  <span className="label">Ready</span>
                  <span className="summary-value">{readyCount === 0 ? "0 ready" : formatNumber(readyCount)}</span>
                </div>
                <div className="summary-cell">
                  <span className="label">Active</span>
                  <span className="summary-value">
                    {activeCount === 0 ? "0 active" : formatNumber(activeCount)}
                  </span>
                </div>
                <div className="summary-cell">
                  <span className="label">Failed</span>
                  <span className="summary-value">
                    {failedCount === 0 ? "0 failed" : formatNumber(failedCount)}
                  </span>
                </div>
                <div className="summary-cell">
                  <span className="label">Known cost on this page</span>
                  <span className="summary-value">
                    {knownCosts.length === 0 ? "—" : knownCost === 0 ? "$0.00" : `$${knownCost.toFixed(4)}`}
                  </span>
                  <span className="meta-note">{costNote}</span>
                </div>
              </section>
              <p className="summary-note">
                Page summary only. Citation counts describe stored links, not answer correctness, and semantic entailment is not evaluated
              </p>

              <div className="runs-layout">
                <section className="runs-list" aria-label="Run history">
                  {items.map((item) => {
                    const cost = costView(item.usage);
                    const selected = item.run_id === selectedRunId;
                    const simulated = item.simulated || item.provider === "reference";
                    return (
                      <button
                        key={item.run_id}
                        type="button"
                        className={selected ? "run-row run-row-active" : "run-row"}
                        onClick={() => update({ run: item.run_id })}
                        aria-pressed={selected}
                      >
                        <span className="run-row-top">
                          <Badge tone={statusTone(item.status)}>{runStatusLabel(item.status)}</Badge>
                          {simulated ? <Badge tone="info">Simulated reference model</Badge> : null}
                          {item.evidence_lost ? <Badge tone="caution">Evidence lost</Badge> : null}
                          <span className="run-row-time">{formatDateTime(item.created_at)}</span>
                        </span>
                        <span className="run-row-question">{excerpt(item.question, 150)}</span>
                        <span className="run-row-meta">
                          {headlineForRun(item)} · {item.provider} / {item.model_id} · {item.strategy} · {item.reranker}
                        </span>
                        <span className="run-row-stats">
                          <span>{formatNumber(item.coverage.selected_passages)} passages</span>
                          <span>{formatLatency(item.usage?.latency_ms)}</span>
                          <span>
                            {cost.text}
                            {cost.note ? ` · ${cost.note}` : ""}
                          </span>
                          <span>{formatNumber(item.validation_attempts)} validation attempts</span>
                          <span>{verificationLabel(item.verification.status)}</span>
                        </span>
                      </button>
                    );
                  })}
                  <div className="pagination" role="navigation" aria-label="Run pages">
                    <button
                      type="button"
                      className="btn btn-secondary btn-small"
                      disabled={offset === 0}
                      onClick={() => update({ offset: String(Math.max(0, offset - PAGE_SIZE)), run: null })}
                    >
                      Previous
                    </button>
                    <span className="pagination-info">
                      {pageStart}-{pageEnd} of {total}
                    </span>
                    <button
                      type="button"
                      className="btn btn-secondary btn-small"
                      disabled={offset + PAGE_SIZE >= total}
                      onClick={() => update({ offset: String(offset + PAGE_SIZE), run: null })}
                    >
                      Next
                    </button>
                  </div>
                </section>

                <section className="runs-detail" aria-label="Run detail">
                  {selectedRunId ? (
                    <RunDetail
                      detail={detail.data}
                      spaceId={spaceId}
                      loading={detail.loading}
                      error={detail.error}
                      reload={detail.reload}
                    />
                  ) : (
                    <EmptyState
                      icon="runs"
                      title="Select a run"
                      message="Choose a row to inspect its claims, citations, model calls and verification"
                    />
                  )}
                </section>
              </div>
            </>
          )}
        </div>
      </div>
    </AppFrame>
  );
}
