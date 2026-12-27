import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import type { AskOut, CorpusList, DemoDocument, DocumentKind } from "../api/types";
import { AppFrame } from "../shell/Sidebar";
import { useAppContext } from "../shell/AppContext";
import { Badge, EmptyState, ErrorState, LoadingState } from "../components/States";
import { Icon } from "../components/Icon";
import { useResource } from "../lib/hooks";
import { DOCUMENT_KINDS as ALL_KINDS } from "../lib/filters";
import {
  excerpt,
  formatHash,
  formatLongDate,
  formatNumber,
  kindLabel,
  kindPlural,
  pluralize,
  titleParts,
} from "../lib/format";
import { describeError } from "../lib/errors";

const DEMO_KINDS: DocumentKind[] = ALL_KINDS;

const SAMPLE_QUESTIONS = [
  {
    id: "recorded",
    label: "Recorded question",
    question: "Where do they require experience evaluating RAG and what in my work confirms it?",
  },
  {
    id: "unrecorded",
    label: "Unrecorded question",
    question: "Which vacancies require a commercial RAG project?",
  },
];

function HighlightedContent({
  document,
  citation,
}: {
  document: DemoDocument;
  citation: AskOut["citations"][number] | null;
}) {
  const content = document.content;
  if (citation) {
    const start = citation.char_start;
    const end = citation.char_end;
    const matches = start >= 0 && end <= content.length && content.slice(start, end) === citation.quote;
    if (matches) {
      return (
        <pre className="document-content" data-ugc>
          {content.slice(0, start)}
          <mark className="exact-highlight">{content.slice(start, end)}</mark>
          {content.slice(end)}
        </pre>
      );
    }
    const found = content.indexOf(citation.quote);
    if (found >= 0) {
      return (
        <pre className="document-content" data-ugc>
          {content.slice(0, found)}
          <mark className="exact-highlight">{citation.quote}</mark>
          {content.slice(found + citation.quote.length)}
        </pre>
      );
    }
  }
  return (
    <pre className="document-content" data-ugc>
      {content}
    </pre>
  );
}

const DEMO_PAGE_SIZE = 20;

export function DemoPage() {
  const { meta, metaLoading, metaError, refreshMeta } = useAppContext();
  const [kind, setKind] = useState<DocumentKind | "">("vacancy");
  const [language, setLanguage] = useState<string>("en");
  const [offset, setOffset] = useState(0);
  const [selectedDocId, setSelectedDocId] = useState<string>("");
  const [askedId, setAskedId] = useState<string>("");
  const [askState, setAskState] = useState<Record<string, { result: AskOut | null; error: unknown; loading: boolean }>>({});
  const [highlightCitation, setHighlightCitation] = useState<AskOut["citations"][number] | null>(null);

  const corpus = useResource<CorpusList>(
    (signal) =>
      meta && !meta.demo_available
        ? Promise.resolve(null as unknown as CorpusList)
        : api.demoCorpus({ limit: 100, offset: 0 }, signal),
    [meta?.demo_available],
  );

  const allItems = corpus.data?.items ?? [];
  const filteredItems = useMemo(
    () =>
      allItems.filter((doc) => {
        if (kind && doc.kind !== kind) return false;
        if (language && doc.metadata.language !== language) return false;
        return true;
      }),
    [allItems, kind, language],
  );
  const items = filteredItems.slice(offset, offset + DEMO_PAGE_SIZE);

  const documentResource = useResource<DemoDocument>(
    (signal) => (selectedDocId ? api.demoDocument(selectedDocId, signal) : Promise.resolve(null as unknown as DemoDocument)),
    [selectedDocId],
  );

  useEffect(() => {
    if (highlightCitation) return;
    if (items.length > 0) {
      const alreadyShown = selectedDocId && items.some((item) => item.id === selectedDocId);
      if (!alreadyShown) {
        setSelectedDocId(items[0].id);
      }
    }
  }, [items, selectedDocId, highlightCitation]);

  const ask = async (id: string, question: string) => {
    if (!meta?.demo_available) return;
    setAskedId(id);
    setAskState((current) => ({
      ...current,
      [id]: { result: current[id]?.result ?? null, error: null, loading: true },
    }));
    try {
      const result = await api.askDemo(question);
      setAskState((current) => ({ ...current, [id]: { result, error: null, loading: false } }));
    } catch (error) {
      setAskState((current) => ({
        ...current,
        [id]: { result: current[id]?.result ?? null, error, loading: false },
      }));
    }
  };

  const openCitation = async (citation: AskOut["citations"][number]) => {
    setHighlightCitation(citation);
    setSelectedDocId(citation.version_id);
  };

  const currentAsk = askedId ? askState[askedId] : undefined;

  if (metaLoading && !meta) {
    return (
      <AppFrame centerTitle="Demo corpus" breadcrumb={<span className="crumb-current">Demo corpus</span>}>
        <div className="page-shell">
          <LoadingState label="Loading demo corpus availability" rows={5} />
        </div>
      </AppFrame>
    );
  }
  if (metaError && !meta) {
    return (
      <AppFrame centerTitle="Demo corpus" breadcrumb={<span className="crumb-current">Demo corpus</span>} onRefresh={refreshMeta}>
        <div className="page-shell">
          <ErrorState error={metaError} onRetry={refreshMeta} title="Mode could not be loaded" />
        </div>
      </AppFrame>
    );
  }
  if (meta && !meta.demo_available) {
    return (
      <AppFrame centerTitle="Demo corpus" breadcrumb={<span className="crumb-current">Demo corpus</span>} onRefresh={refreshMeta}>
        <div className="page-shell">
          <div className="page-column wide">
            <div className="page-head">
              <h1>Demo corpus</h1>
              <p className="page-lead">Read-only simulated corpus with pre-recorded answers</p>
            </div>
            <EmptyState
              icon="demo"
              title="Demo corpus is unavailable in live mode"
              message="The server reports that the demo corpus is available only in demo mode. Demo browse and recorded question actions are disabled"
              action={
                <Link className="btn btn-primary" to="/">
                  <Icon name="spaces" size={15} />
                  Open personal spaces
                </Link>
              }
            />
          </div>
        </div>
      </AppFrame>
    );
  }

  const list = corpus.data;
  const counts = list?.counts;
  const selectedDoc = documentResource.data;
  const citationForDoc =
    highlightCitation && selectedDoc && highlightCitation.version_id === selectedDoc.id ? highlightCitation : null;

  return (
    <AppFrame
      centerTitle="Demo corpus"
      breadcrumb={<span className="crumb-current">Demo corpus</span>}
      onRefresh={() => {
        corpus.reload();
        if (selectedDocId) documentResource.reload();
      }}
    >
      <div className="page-shell">
        <div className="page-column wide">
          <div className="page-head">
            <h1>Demo corpus</h1>
            <p className="demo-status-line">Read-only demo corpus · Simulated data · Simulated reference model</p>
            <p className="page-lead">
              Synthetic vacancies, profile materials and notes in a separate read-only workspace. Personal spaces, reports and runs are never mixed with this corpus
            </p>
          </div>

          {list ? (
            <div className="demo-meta-strip">
              <div className="summary-cell">
                <span className="label">Documents</span>
                <span className="summary-value">{formatNumber(list.counts.total)}</span>
              </div>
              <div className="summary-cell">
                <span className="label">Sources</span>
                <span className="summary-value">{formatNumber(list.counts.sources)}</span>
              </div>
              <div className="summary-cell">
                <span className="label">Unique content hashes</span>
                <span className="summary-value">{formatNumber(list.counts.content_hashes)}</span>
              </div>
              <div className="summary-cell">
                <span className="label">Corpus revision</span>
                <span className="summary-value mono">{formatShortValue(list.corpus_revision)}</span>
              </div>
              <div className="summary-cell">
                <span className="label">Integrity</span>
                <span className="summary-value">{list.integrity}</span>
              </div>
            </div>
          ) : null}

          <div className="demo-filter-row" role="group" aria-label="Filter demo documents by kind">
            <button
              type="button"
              className={kind === "" ? "chip chip-active" : "chip"}
              aria-pressed={kind === ""}
              onClick={() => {
                setKind("");
                setOffset(0);
              }}
            >
              All kinds
            </button>
            {DEMO_KINDS.map((item) => (
              <button
                key={item}
                type="button"
                className={kind === item ? "chip chip-active" : "chip"}
                aria-pressed={kind === item}
                onClick={() => {
                  setKind(item);
                  setOffset(0);
                  setHighlightCitation(null);
                }}
              >
                {kindPlural(item)}
                {counts && counts.by_kind[item] !== undefined ? ` · ${formatNumber(counts.by_kind[item])}` : ""}
              </button>
            ))}
          </div>
          <div className="demo-filter-row" role="group" aria-label="Filter demo documents by language">
            {[
              { value: "", label: "All languages" },
              { value: "en", label: "English" },
              { value: "ru", label: "Russian" },
            ].map((option) => (
              <button
                key={option.value || "all"}
                type="button"
                className={language === option.value ? "chip chip-active" : "chip"}
                aria-pressed={language === option.value}
                onClick={() => {
                  setLanguage(option.value);
                  setOffset(0);
                  setHighlightCitation(null);
                }}
              >
                {option.label}
              </button>
            ))}
          </div>

          <section className="section-block" aria-labelledby="demo-question-heading">
            <div className="section-head">
              <h2 id="demo-question-heading">Recorded questions</h2>
              <span className="section-meta">Pre-recorded answers through /ask · simulated reference model</span>
            </div>
            <div className="question-buttons">
              {SAMPLE_QUESTIONS.map((sample) => {
                const state = askState[sample.id];
                return (
                  <button
                    key={sample.id}
                    type="button"
                    className={askedId === sample.id ? "question-card question-card-active" : "question-card"}
                    onClick={() => void ask(sample.id, sample.question)}
                    disabled={state?.loading}
                  >
                    <span className="question-card-label">{sample.label}</span>
                    <span className="question-card-text">{sample.question}</span>
                    <span className="meta-note">{state?.loading ? "Asking" : "Ask"}</span>
                  </button>
                );
              })}
            </div>
            {currentAsk?.error ? (
              <div className="inline-alert inline-alert-caution" role="alert">
                <strong>{describeError(currentAsk.error).code === "demo_fixture_not_found" ? "No pre-recorded answer" : "The request failed"}</strong>
                <span>{describeError(currentAsk.error).message}</span>
              </div>
            ) : null}
            {currentAsk?.result ? (
              <div className="demo-answer" aria-label="Recorded answer">
                <div className="eyebrow-row">
                  <Badge tone="info">Simulated reference model</Badge>
                  <Badge tone="neutral">Pre-recorded</Badge>
                  <Badge tone={currentAsk.result.outcome === "answered" ? "success" : "caution"}>
                    {currentAsk.result.outcome === "answered" ? "Answered" : "Insufficient evidence"}
                  </Badge>
                </div>
                {currentAsk.result.claims.length > 0 ? (
                  <div className="claims-block">
                    <h3>Claims</h3>
                    <ol className="claim-list">
                      {currentAsk.result.claims.map((claim, index) => (
                        <li key={index} className="claim-item">
                          <div className="claim-text" data-ugc>
                            {claim.claim}
                            <Badge tone={claim.status === "cited" ? "success" : "caution"}>
                              {claim.status.replaceAll("_", " ")}
                            </Badge>
                          </div>
                          <div className="citation-chips">
                            {claim.citation_version_ids.map((versionId) => {
                              const citation = currentAsk.result?.citations.find((item) => item.version_id === versionId);
                              if (!citation) return null;
                              return (
                                <button
                                  key={versionId}
                                  type="button"
                                  className="citation-chip"
                                  onClick={() => void openCitation(citation)}
                                >
                                  Open cited passage
                                </button>
                              );
                            })}
                          </div>
                        </li>
                      ))}
                    </ol>
                  </div>
                ) : null}
                {currentAsk.result.missing_evidence.length > 0 ? (
                  <div className="missing-evidence">
                    <span className="label">Missing evidence</span>
                    <ul>
                      {currentAsk.result.missing_evidence.map((item, index) => (
                        <li key={index} data-ugc>
                          {item}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {currentAsk.result.citations.length > 0 ? (
                  <div className="citation-source-list">
                    <h3>Citations</h3>
                    <ul>
                      {currentAsk.result.citations.map((citation) => (
                        <li key={`${citation.version_id}-${citation.char_start}`}>
                          <button
                            type="button"
                            className={
                              highlightCitation?.version_id === citation.version_id &&
                              highlightCitation.char_start === citation.char_start
                                ? "citation-row-link citation-row-active"
                                : "citation-row-link"
                            }
                            onClick={() => void openCitation(citation)}
                          >
                            <span className="citation-kind">
                              Version {citation.revision} · offsets {citation.char_start}-{citation.char_end}
                            </span>
                            <span data-ugc>{citation.quote}</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>
            ) : null}
          </section>

          <div className="demo-layout">
            <section className="demo-list-pane" aria-label="Demo documents">
              {corpus.loading && !corpus.data ? (
                <LoadingState label="Loading demo documents" rows={5} />
              ) : corpus.error ? (
                <ErrorState error={corpus.error} onRetry={corpus.reload} title="Demo corpus could not be loaded" />
              ) : items.length === 0 ? (
                <EmptyState
                  icon="demo"
                  title={`No ${kind ? kindPlural(kind).toLowerCase() : "documents"} in this demo filter`}
                  message="Choose another kind to browse the rest of the read-only corpus"
                  action={
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => {
                        setKind("");
                        setLanguage("en");
                        setOffset(0);
                      }}
                    >
                      Clear filter
                    </button>
                  }
                />
              ) : (
                <div className="demo-doc-list" role="list">
                  {items.map((doc) => {
                    const parts = titleParts(doc.title, doc.metadata);
                    const selected = doc.id === selectedDocId;
                    return (
                      <button
                        key={doc.id}
                        type="button"
                        role="listitem"
                        className={selected ? "demo-doc-row demo-doc-row-active" : "demo-doc-row"}
                        onClick={() => {
                          setSelectedDocId(doc.id);
                          setHighlightCitation(null);
                        }}
                        aria-pressed={selected}
                      >
                        <span className="demo-doc-row-top">
                          <span className="demo-doc-title" data-ugc>
                            {parts.primary}
                          </span>
                          <span className="meta-note">{kindLabel(doc.kind)}</span>
                        </span>
                        <span className="meta-note" data-ugc>
                          {parts.secondary ?? `Revision ${doc.revision}`}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
              {corpus.data && filteredItems.length > DEMO_PAGE_SIZE ? (
                <div className="pagination demo-pagination" role="navigation" aria-label="Demo document pages">
                  <button
                    type="button"
                    className="btn btn-secondary btn-small"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - DEMO_PAGE_SIZE))}
                  >
                    Previous
                  </button>
                  <span className="pagination-info">
                    {offset + 1}-{Math.min(offset + DEMO_PAGE_SIZE, filteredItems.length)} of {filteredItems.length}
                  </span>
                  <button
                    type="button"
                    className="btn btn-secondary btn-small"
                    disabled={offset + DEMO_PAGE_SIZE >= filteredItems.length}
                    onClick={() => setOffset(offset + DEMO_PAGE_SIZE)}
                  >
                    Next
                  </button>
                </div>
              ) : null}
            </section>

            <section className="demo-detail-pane" aria-label="Demo document">
              {!selectedDocId ? (
                <EmptyState
                  icon="file"
                  title="Select a demo document"
                  message="Choose a document on the left to read its full synthetic content"
                />
              ) : documentResource.loading && !documentResource.data ? (
                <LoadingState label="Loading demo document" rows={5} />
              ) : documentResource.error ? (
                <ErrorState
                  error={documentResource.error}
                  onRetry={documentResource.reload}
                  title="Demo document could not be loaded"
                />
              ) : selectedDoc ? (
                <article className="demo-document">
                  <div className="demo-document-head">
                    <Badge tone="neutral">{kindLabel(selectedDoc.kind)}</Badge>
                    <Badge tone="info">Simulated data</Badge>
                    <span className="meta-note">
                      Revision {selectedDoc.revision} · hash {formatHash(selectedDoc.content_hash)}
                    </span>
                  </div>
                  <h2 data-ugc>{selectedDoc.title}</h2>
                  <p className="meta-line">
                    {selectedDoc.corpus_revision} · {formatLongDate(selectedDoc.metadata.posted_at as string | undefined)}
                  </p>
                  <HighlightedContent document={selectedDoc} citation={citationForDoc} />
                </article>
              ) : null}
            </section>
          </div>
          {list && filteredItems.length > DEMO_PAGE_SIZE ? (
            <p className="meta-note">
              Showing {items.length} of {pluralize(filteredItems.length, "document")} in this language
            </p>
          ) : null}
          {highlightCitation ? (
            <p className="meta-note">
              Highlighted from the recorded citation at offsets {highlightCitation.char_start}-{highlightCitation.char_end}
              {excerpt(highlightCitation.quote, 60) ? ` · ${excerpt(highlightCitation.quote, 60)}` : ""}
            </p>
          ) : null}
        </div>
      </div>
    </AppFrame>
  );
}

function formatShortValue(value: string): string {
  return value.length > 14 ? value.slice(0, 14) : value;
}
