import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useParams, useSearchParams } from "react-router";
import { api, ApiError, makeIdempotencyKey } from "../api/client";
import type {
  CareerReport,
  DocumentKind,
  Job,
  SkillDetail,
  SkillMatrix,
  Source,
  SourceDetail,
  SourceList,
} from "../api/types";
import { AppFrame } from "../shell/Sidebar";
import { Badge, EmptyState, ErrorState, Keycap, LoadingState, SourceGlyph } from "../components/States";
import { Icon } from "../components/Icon";
import { Dialog } from "../components/Dialog";
import { useResource } from "../lib/hooks";
import { useJobTracker } from "../lib/jobs";
import { IdempotencyKeeper } from "../lib/latest";
import { stableStringify } from "../lib/filters";
import { STARTER_SOURCES, type StarterSource } from "../lib/samples";
import {
  JOB_STAGE_LABELS,
  classificationLabel,
  errorLabel,
  excerpt,
  formatDateTime,
  formatHash,
  formatLongDate,
  formatNumber,
  formatShortDate,
  isTerminalJob,
  kindLabel,
  kindPlural,
  pluralize,
  priorityLabel,
  sourceState,
  titleParts,
} from "../lib/format";
import { describeError } from "../lib/errors";
import { PollTimeoutError, pollUntil } from "../lib/poll";
import { isAbortError } from "../lib/hooks";
import { DOCUMENT_KINDS } from "../lib/filters";

type TabKey = "overview" | "evidence" | "source";

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.closest("input, textarea, select, [contenteditable='true']")) return true;
  return Boolean(target.closest("dialog[open]"));
}

function JobStatusLine({
  job,
  timedOut,
  error,
  onRefresh,
  onRetry,
}: {
  job: Job | null;
  timedOut: boolean;
  error: unknown;
  onRefresh: () => void;
  onRetry: () => void;
}) {
  if (!job) return null;
  if (job.stage === "failed") {
    return (
      <div className="inline-alert inline-alert-danger" role="alert">
        <strong>Failed</strong>
        <span>{errorLabel(job.error_code, job.reason)}</span>
        {job.retryable ? (
          <button type="button" className="btn btn-secondary btn-small" onClick={onRetry}>
            Retry processing
          </button>
        ) : null}
      </div>
    );
  }
  if (job.stage === "ready") {
    return (
      <div className="inline-alert inline-alert-success" role="status">
        <strong>Ready</strong>
        <span>Version published and indexed</span>
      </div>
    );
  }
  if (job.stage === "cancelled") {
    return (
      <div className="inline-alert inline-alert-caution" role="status">
        <strong>Cancelled</strong>
        <span>{job.reason ?? "Processing was cancelled"}</span>
      </div>
    );
  }
  if (error) {
    return <ErrorState error={error} onRetry={onRefresh} title="Job status could not be loaded" />;
  }
  return (
    <div className="job-line" role="status" aria-live="polite">
      <span className="job-dot" aria-hidden="true" />
      <span>
        {JOB_STAGE_LABELS[job.stage] ?? job.stage} · attempt {job.attempt} of {job.max_attempts}
      </span>
      {timedOut ? (
        <>
          <span className="meta-note">Still processing after three minutes</span>
          <button type="button" className="btn btn-secondary btn-small" onClick={onRefresh}>
            Refresh status
          </button>
        </>
      ) : null}
    </div>
  );
}

function StarterRow({
  starter,
  spaceId,
  onAdded,
}: {
  starter: StarterSource;
  spaceId: string;
  onAdded: (sourceId: string, starter: StarterSource) => void;
}) {
  const keeper = useRef(new IdempotencyKeeper(makeIdempotencyKey));
  const tracker = useJobTracker();
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<unknown>(null);
  const [started, setStarted] = useState(false);

  const add = async () => {
    setAdding(true);
    setAddError(null);
    try {
      const body = {
        kind: starter.kind,
        title: starter.title,
        content: starter.content,
        source_uri: starter.source_uri,
        metadata: starter.metadata,
      };
      const key = keeper.current.keyFor(stableStringify(body));
      const job = await api.importText(spaceId, body, key);
      setStarted(true);
      tracker.track(job, (done) => {
        if (done.stage === "ready" && done.source_id) {
          keeper.current.reset();
          onAdded(done.source_id, starter);
        }
      });
    } catch (caught) {
      setAddError(caught);
    } finally {
      setAdding(false);
    }
  };

  const retry = async () => {
    try {
      await tracker.retry();
    } catch (caught) {
      setAddError(caught);
    }
  };

  const parts = titleParts(starter.title);
  return (
    <div className="starter-row">
      <div className="starter-mark" aria-hidden="true">
        <SourceGlyph label={parts.secondary ?? parts.primary} size={24} />
      </div>
      <div className="starter-main">
        <div className="starter-title" data-ugc>
          {parts.primary}
        </div>
        <div className="starter-sub" data-ugc>
          {parts.secondary ?? kindLabel(starter.kind)} · {starter.description}
        </div>
        {addError ? (
          <div className="form-error" role="alert">
            <span>{describeError(addError).message}</span>
            <button type="button" className="btn btn-secondary btn-small" onClick={() => void add()} disabled={adding}>
              Retry add
            </button>
          </div>
        ) : null}
        {started ? (
          <JobStatusLine
            job={tracker.job}
            timedOut={tracker.timedOut}
            error={tracker.error}
            onRefresh={tracker.refresh}
            onRetry={() => void retry()}
          />
        ) : null}
      </div>
      <button
        type="button"
        className="btn btn-secondary btn-small"
        onClick={() => void add()}
        disabled={adding || Boolean(tracker.job && !isTerminalJob(tracker.job))}
      >
        <Icon name="plus" size={13} />
        {adding ? "Adding" : tracker.job?.stage === "failed" ? "Add again" : "Add sample"}
      </button>
    </div>
  );
}

function ImportDialog({
  open,
  onClose,
  spaceId,
  defaultKind,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  spaceId: string;
  defaultKind: DocumentKind;
  onImported: (job: Job) => void;
}) {
  const keeper = useRef(new IdempotencyKeeper(makeIdempotencyKey));
  const tracker = useJobTracker();
  const [mode, setMode] = useState<"paste" | "file">("paste");
  const [kind, setKind] = useState<DocumentKind>(defaultKind);
  const [title, setTitle] = useState("");
  const [sourceUri, setSourceUri] = useState("");
  const [content, setContent] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setMode("paste");
    setKind(defaultKind);
    setTitle("");
    setSourceUri("");
    setContent("");
    setFile(null);
    setFieldError(null);
    setSubmitError(null);
    setSubmitting(false);
    keeper.current.reset();
    tracker.track(null);
  }, [open, defaultKind]);

  const close = () => {
    tracker.track(null);
    onClose();
  };

  const send = async () => {
    setFieldError(null);
    setSubmitError(null);
    const trimmedTitle = title.trim();
    if (!trimmedTitle || trimmedTitle.length > 200) {
      setFieldError("Enter a title between 1 and 200 characters");
      return;
    }
    if (mode === "paste" && !content.trim()) {
      setFieldError("Paste the source text before importing");
      return;
    }
    if (mode === "file" && !file) {
      setFieldError("Choose a TXT, MD or PDF file");
      return;
    }
    if (mode === "file" && file && file.size > 10 * 1024 * 1024) {
      setFieldError("The file exceeds the 10 MiB limit");
      return;
    }
    const signature =
      mode === "paste"
        ? stableStringify({ kind, title: trimmedTitle, source_uri: sourceUri.trim(), content })
        : stableStringify({
            kind,
            title: trimmedTitle,
            source_uri: sourceUri.trim(),
            file: file ? `${file.name}:${file.size}:${file.lastModified}` : "",
          });
    const key = keeper.current.keyFor(signature);
    setSubmitting(true);
    try {
      let job: Job;
      if (mode === "paste") {
        const body: { kind: DocumentKind; title: string; content: string; source_uri?: string } = {
          kind,
          title: trimmedTitle,
          content,
        };
        if (sourceUri.trim()) body.source_uri = sourceUri.trim();
        job = await api.importText(spaceId, body, key);
      } else {
        const form = new FormData();
        form.append("kind", kind);
        form.append("title", trimmedTitle);
        if (sourceUri.trim()) form.append("source_uri", sourceUri.trim());
        if (file) form.append("file", file, file.name);
        job = await api.importFile(spaceId, form, key);
      }
      tracker.track(job, (done) => {
        if (done.stage === "ready") {
          keeper.current.reset();
          onImported(done);
        }
      });
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "validation_error" && caught.details.length > 0) {
        setFieldError(caught.details.map((item) => item.msg).join("; "));
      } else {
        setSubmitError(caught);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    void send();
  };

  const retryJob = async () => {
    try {
      await tracker.retry();
    } catch (caught) {
      setSubmitError(caught);
    }
  };

  return (
    <Dialog open={open} onClose={close} title="Import source">
      <form className="dialog-form" onSubmit={submit} noValidate>
        <div className="segmented" role="group" aria-label="Import mode">
          <button type="button" className={mode === "paste" ? "segment segment-active" : "segment"} aria-pressed={mode === "paste"} onClick={() => setMode("paste")}>
            Paste text
          </button>
          <button type="button" className={mode === "file" ? "segment segment-active" : "segment"} aria-pressed={mode === "file"} onClick={() => setMode("file")}>
            Upload file
          </button>
        </div>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="import-kind">Kind</label>
            <select id="import-kind" value={kind} onChange={(event) => setKind(event.target.value as DocumentKind)}>
              {DOCUMENT_KINDS.map((item) => (
                <option key={item} value={item}>
                  {kindLabel(item)}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="import-title">Title</label>
            <input id="import-title" type="text" value={title} maxLength={200} onChange={(event) => setTitle(event.target.value)} />
          </div>
        </div>
        <div className="field">
          <label htmlFor="import-uri">Source URL or reference</label>
          <input
            id="import-uri"
            type="text"
            value={sourceUri}
            placeholder="Optional metadata only; the page is not fetched"
            onChange={(event) => setSourceUri(event.target.value)}
          />
        </div>
        {mode === "paste" ? (
          <div className="field">
            <label htmlFor="import-content">Text</label>
            <textarea
              id="import-content"
              rows={7}
              value={content}
              placeholder="Paste the source text here"
              onChange={(event) => setContent(event.target.value)}
            />
          </div>
        ) : (
          <div className="field">
            <label htmlFor="import-file">File</label>
            <input
              id="import-file"
              type="file"
              accept=".txt,.md,.pdf,text/plain,text/markdown,application/pdf"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
            <p className="meta-note">TXT, MD or text PDF up to 10 MiB, 100 pages and 300,000 characters</p>
          </div>
        )}
        {fieldError ? (
          <div className="field-error" role="alert">
            {fieldError}
          </div>
        ) : null}
        {submitError ? <ErrorState error={submitError} onRetry={() => void send()} title="Import could not be started" retryLabel="Retry import" /> : null}
        {tracker.error ? <ErrorState error={tracker.error} onRetry={tracker.refresh} title="Job status could not be loaded" /> : null}
        {tracker.job ? (
          <JobStatusLine
            job={tracker.job}
            timedOut={tracker.timedOut}
            error={tracker.error}
            onRefresh={tracker.refresh}
            onRetry={() => void retryJob()}
          />
        ) : null}
        <div className="dialog-actions">
          <button type="button" className="btn btn-secondary" onClick={close}>
            Close
          </button>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={submitting || Boolean(tracker.job && !isTerminalJob(tracker.job))}
          >
            <Icon name="upload" size={14} />
            {submitting ? "Starting" : "Import source"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function VersionDialog({
  open,
  onClose,
  spaceId,
  source,
  onPublished,
}: {
  open: boolean;
  onClose: () => void;
  spaceId: string;
  source: SourceDetail;
  onPublished: (job: Job) => void;
}) {
  const keeper = useRef(new IdempotencyKeeper(makeIdempotencyKey));
  const tracker = useJobTracker();
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setFile(null);
    setTitle("");
    setFieldError(null);
    setSubmitError(null);
    setSubmitting(false);
    keeper.current.reset();
    tracker.track(null);
  }, [open]);

  const close = () => {
    tracker.track(null);
    onClose();
  };

  const sendVersion = async () => {
    setFieldError(null);
    setSubmitError(null);
    if (!file) {
      setFieldError("Choose a TXT, MD or PDF file");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setFieldError("The file exceeds the 10 MiB limit");
      return;
    }
    const signature = stableStringify({
      source: source.id,
      title: title.trim(),
      file: `${file.name}:${file.size}:${file.lastModified}`,
    });
    const key = keeper.current.keyFor(signature);
    setSubmitting(true);
    try {
      const form = new FormData();
      if (title.trim()) form.append("title", title.trim());
      form.append("file", file, file.name);
      const job = await api.uploadVersion(spaceId, source.id, form, key);
      tracker.track(job, (done) => {
        if (done.stage === "ready") {
          keeper.current.reset();
          onPublished(done);
        }
      });
    } catch (caught) {
      setSubmitError(caught);
    } finally {
      setSubmitting(false);
    }
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    void sendVersion();
  };

  return (
    <Dialog open={open} onClose={close} title="Upload new version">
      <form className="dialog-form" onSubmit={submit} noValidate>
        <p className="meta-note">
          The current version v{source.current_version?.revision ?? "—"} stays readable until the new version is published
        </p>
        <div className="field">
          <label htmlFor="version-file">File</label>
          <input
            id="version-file"
            type="file"
            accept=".txt,.md,.pdf,text/plain,text/markdown,application/pdf"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
        </div>
        <div className="field">
          <label htmlFor="version-title">Version title</label>
          <input
            id="version-title"
            type="text"
            value={title}
            maxLength={200}
            placeholder="Optional; keeps the current source title by default"
            onChange={(event) => setTitle(event.target.value)}
          />
        </div>
        {fieldError ? (
          <div className="field-error" role="alert">
            {fieldError}
          </div>
        ) : null}
        {submitError ? <ErrorState error={submitError} title="Version upload could not be started" onRetry={() => void sendVersion()} retryLabel="Retry upload" /> : null}
        {tracker.error ? <ErrorState error={tracker.error} onRetry={tracker.refresh} title="Job status could not be loaded" /> : null}
        {tracker.job ? (
          <JobStatusLine
            job={tracker.job}
            timedOut={tracker.timedOut}
            error={tracker.error}
            onRefresh={tracker.refresh}
            onRetry={() => void tracker.retry().catch(setSubmitError)}
          />
        ) : null}
        <div className="dialog-actions">
          <button type="button" className="btn btn-secondary" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={submitting || Boolean(tracker.job && !isTerminalJob(tracker.job))}>
            <Icon name="upload" size={14} />
            {submitting ? "Starting" : "Upload version"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function DeleteDialog({
  open,
  onClose,
  spaceId,
  source,
  onDeleted,
}: {
  open: boolean;
  onClose: () => void;
  spaceId: string;
  source: SourceDetail;
  onDeleted: (result: { deleted_at: string; source_id: string }) => void;
}) {
  const [typed, setTyped] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const parts = titleParts(source.title, source.current_version?.metadata);

  useEffect(() => {
    if (open) {
      setTyped("");
      setError(null);
      setDeleting(false);
    }
  }, [open]);

  const remove = async () => {
    if (typed.trim().toUpperCase() !== "DELETE") return;
    setDeleting(true);
    setError(null);
    try {
      const result = await api.deleteSource(spaceId, source.id);
      onDeleted({ deleted_at: result.deleted_at, source_id: result.source_id });
    } catch (caught) {
      setError(caught);
    } finally {
      setDeleting(false);
    }
  };

  const confirm = (event: React.FormEvent) => {
    event.preventDefault();
    void remove();
  };

  return (
    <Dialog open={open} onClose={onClose} title="Delete source">
      <form className="dialog-form" onSubmit={confirm}>
        <p>
          Delete <strong data-ugc>{parts.primary}</strong>? Its versions and stored content are removed and the source becomes a tombstone without content
        </p>
        <div className="field">
          <label htmlFor="delete-confirm">Type DELETE to confirm</label>
          <input
            id="delete-confirm"
            type="text"
            value={typed}
            autoComplete="off"
            onChange={(event) => setTyped(event.target.value)}
          />
        </div>
        {error ? <ErrorState error={error} title="Delete failed" onRetry={() => void remove()} retryLabel="Retry delete" /> : null}
        <div className="dialog-actions">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn btn-danger" disabled={deleting || typed.trim().toUpperCase() !== "DELETE"}>
            <Icon name="trash" size={14} />
            {deleting ? "Deleting" : "Delete source"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

interface EvidenceBundle {
  report: CareerReport;
  details: SkillDetail[];
  extraSources: Map<string, Source>;
  incomplete: boolean;
}

function EvidencePanel({
  spaceId,
  source,
  sources,
}: {
  spaceId: string;
  source: SourceDetail;
  sources: Source[];
}) {
  const evidence = useResource<EvidenceBundle | null>(async (signal) => {
    if (source.kind !== "vacancy") return null;
    const reportList = await api.listReports(spaceId, 1, 0, signal);
    if (reportList.items.length === 0) return null;
    const report = await api.getReport(reportList.items[0].report_id, signal);
    const details = await Promise.all(
      report.skills.map(async (skill) => {
        let offset = 0;
        while (true) {
          const page = await api.getSkillDetail(report.report_id, skill.skill_id, 100, offset, signal);
          if (!page.vacancies.length || page.vacancies.some((item) => item.source_id === source.id)) return page;
          offset += page.vacancies.length;
          if (offset >= page.pagination.total) return page;
        }
      }),
    );
    const needed = new Set<string>();
    for (const detail of details) {
      if (!detail.vacancies.some((item) => item.source_id === source.id)) continue;
      const skill = report.skills.find((item) => item.skill_id === detail.skill.skill_id) ?? detail.skill;
      for (const item of skill.profile_evidence) {
        if (!item.evidence_lost && !sources.some((s) => s.id === item.source_id)) needed.add(item.source_id);
      }
    }
    const extraSources = new Map<string, Source>();
    let incomplete = false;
    for (const id of needed) {
      try {
        extraSources.set(id, await api.getSource(spaceId, id, signal));
      } catch (error) {
        if (signal.aborted) throw error;
        if (!(error instanceof ApiError && error.status === 404)) incomplete = true;
      }
    }
    return { report, details, extraSources, incomplete };
  }, [spaceId, source.id, source.kind]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  const rows = useMemo(() => {
    if (!evidence.data) return [];
    const result: Array<{ requirement: SkillDetail["vacancies"][number]; skill: SkillMatrix }> = [];
    for (const detail of evidence.data.details) {
      const requirement = detail.vacancies.find((item) => item.source_id === source.id);
      if (!requirement) continue;
      const skill = evidence.data.report.skills.find((item) => item.skill_id === requirement.skill_id) ?? detail.skill;
      result.push({ requirement, skill });
    }
    result.sort((left, right) => {
      const rank: Record<string, number> = { required: 0, preferred: 1, ambiguous: 2 };
      const leftRank = rank[left.requirement.effective_priority ?? ""] ?? 3;
      const rightRank = rank[right.requirement.effective_priority ?? ""] ?? 3;
      if (leftRank !== rightRank) return leftRank - rightRank;
      return left.skill.skill_label.localeCompare(right.skill.skill_label);
    });
    return result;
  }, [evidence.data, source.id]);

  useEffect(() => {
    if (!evidence.data) return;
    const target = rows.find(({ requirement, skill }) =>
      requirement.effective_priority === "required" &&
      skill.profile_status !== "confirmed" &&
      skill.learning_only_count > 0
    );
    setExpanded(new Set(target ? [target.requirement.requirement_id] : []));
  }, [rows, evidence.data]);

  if (source.kind !== "vacancy") {
    return (
      <div className="detail-tab-body">
        <EmptyState
          icon="compare"
          title="Evidence is mapped for vacancies"
          message="Create a Compare report to map requirements and profile evidence for vacancy sources"
          action={
            <Link className="btn btn-secondary" to={`/spaces/${spaceId}/compare`}>
              Open Compare
            </Link>
          }
        />
      </div>
    );
  }
  if (evidence.loading && !evidence.data) return <LoadingState label="Loading vacancy evidence" rows={5} />;
  if (evidence.error) return <ErrorState error={evidence.error} onRetry={evidence.reload} title="Evidence could not be loaded" />;
  if (!evidence.data) {
    return (
      <div className="detail-tab-body">
        <EmptyState
          icon="compare"
          title="No saved report includes this vacancy"
          message="Create a Compare report for this workspace to extract requirements and map resume or project evidence"
          action={
            <Link className="btn btn-primary" to={`/spaces/${spaceId}/compare`}>
              <Icon name="compare" size={15} />
              Create a report
            </Link>
          }
        />
      </div>
    );
  }
  if (rows.length === 0) {
    return (
      <div className="detail-tab-body">
        <EmptyState
          icon="compare"
          title="No matching requirements in the latest report"
          message="Check the report filters and the vacancy version, or create a new report"
          action={
            <Link className="btn btn-secondary" to={`/spaces/${spaceId}/compare?report=${evidence.data.report.report_id}`}>
              Open the report
            </Link>
          }
        />
      </div>
    );
  }

  const reportId = evidence.data.report.report_id;
  return (
    <div className="detail-tab-body evidence-body">
      <div className="requirements-head">
        <h2>Requirements</h2>
      </div>
      {evidence.data.incomplete && (
        <div className="inline-alert inline-alert-caution" role="status">
          Some source links are unavailable
          <button type="button" className="link-button" onClick={evidence.reload}>Retry links</button>
        </div>
      )}
      {rows.some(({ requirement }) => requirement.version_id !== source.current_version_id) && (
        <div className="inline-alert inline-alert-caution" role="status">
          These requirements refer to an earlier vacancy version
        </div>
      )}
      {evidence.data.report.evidence_lost ? (
        <div className="inline-alert inline-alert-caution" role="status">
          Some evidence was deleted after this report. Lost quotes stay marked as deleted
        </div>
      ) : null}
      <div className="requirements-list">
        {rows.map(({ requirement, skill }) => {
          const open = expanded.has(requirement.requirement_id);
          const panelId = `req-panel-${requirement.requirement_id}`;
          const profileEvidence = skill.profile_evidence;
          const lostCount = profileEvidence.filter((item) => item.evidence_lost).length;
          const sortedProfile = profileEvidence.filter((item) => !item.evidence_lost).sort((left, right) => {
            const rank: Record<string, number> = {
              resume_experience: 0,
              project_practice: 0,
              learning_only: 1,
              unclassified: 2,
              intention: 3,
              negative: 4,
            };
            return (rank[left.classification] ?? 5) - (rank[right.classification] ?? 5);
          });
          const majorProfile = sortedProfile.filter((item) =>
            ["resume_experience", "project_practice", "learning_only"].includes(item.classification),
          );
          const minorProfile = sortedProfile.filter(
            (item) => !["resume_experience", "project_practice", "learning_only"].includes(item.classification),
          );
          const primary = majorProfile[0];
          const renderEvidence = (item: (typeof majorProfile)[number]) => {
            const profileSource = sources.find((s) => s.id === item.source_id) ?? evidence.data?.extraSources.get(item.source_id);
            const profileParts = titleParts(
              profileSource?.title ?? item.source_title ?? kindLabel(item.source_kind),
              profileSource?.current_version?.metadata,
            );
            const revision =
              profileSource?.current_version?.id === item.version_id
                ? profileSource.current_version.revision
                : undefined;
            const sourceLabel = `${profileParts.primary}${revision ? ` · v${revision}` : " · Saved excerpt"}`;
            const isLearning = item.classification === "learning_only";
            return (
              <div className="profile-hit-block" key={item.evidence_id}>
                {!revision ? (
                  <span className="profile-source-link">{sourceLabel}</span>
                ) : (
                  <Link
                    className="profile-source-link"
                    to={`/spaces/${spaceId}/materials?source=${item.source_id}&tab=source`}
                  >
                    <Icon name="link" size={13} />
                    {sourceLabel}
                  </Link>
                )}
                {item.quote ? (
                  <blockquote className="evidence-quote profile-quote">
                    <span className="evidence-quote-text" data-ugc>
                      {item.quote}
                    </span>
                  </blockquote>
                ) : null}
                <div className="profile-hit">
                  <span
                    className={isLearning ? "caution-ring" : "profile-dot profile-dot-confirmed"}
                    aria-hidden="true"
                  />
                  <span className="profile-status-text">{classificationLabel(item.classification)}</span>
                  <Link
                    className="review-link"
                    to={`/spaces/${spaceId}/compare?report=${reportId}&skill=${skill.skill_id}`}
                  >
                    Review <Icon name="external" size={11} />
                  </Link>
                </div>
              </div>
            );
          };
          return (
            <div className="req-accordion" key={requirement.requirement_id}>
              <button
                type="button"
                className="req-row"
                aria-expanded={open}
                aria-controls={panelId}
                onClick={() =>
                  setExpanded((current) => {
                    const next = new Set(current);
                    if (next.has(requirement.requirement_id)) next.delete(requirement.requirement_id);
                    else next.add(requirement.requirement_id);
                    return next;
                  })
                }
              >
                <span className="req-chevron" aria-hidden="true">
                  <Icon name={open ? "chevronDown" : "chevronRight"} size={18} />
                </span>
                <span className="req-label" data-ugc>
                  {skill.skill_label}
                </span>
                <span className="req-status">
                  {requirement.review_required ? "Review" : priorityLabel(requirement.effective_priority)}
                </span>
              </button>
              <div className={open ? "req-panel req-panel-open" : "req-panel"} id={panelId} inert={!open}>
                <div className="req-panel-inner">
                  {requirement.evidence_lost ? (
                    <p className="muted">Evidence deleted after this run</p>
                  ) : requirement.evidence.length === 0 ? (
                    <p className="muted">No stored requirement quote for this row</p>
                  ) : (
                    Array.from(
                      new Map(
                        requirement.evidence.map((item) => [
                          `${item.quote ?? ""}|${item.priority}|${item.group_id ?? ""}|${item.alternative_index ?? ""}`,
                          item,
                        ]),
                      ).values(),
                    ).map((item) => (
                      <blockquote className="evidence-quote requirement-quote" key={item.evidence_id}>
                        <span className="evidence-quote-text" data-ugc>
                          {item.quote ?? "Evidence deleted after this run"}
                        </span>
                        {item.priority !== requirement.effective_priority ? (
                          <span className="evidence-quote-meta">
                            {priorityLabel(item.priority)}
                            {item.alternative_index !== null ? ` · alternative ${item.alternative_index + 1}` : ""}
                          </span>
                        ) : null}
                      </blockquote>
                    ))
                  )}
                  {profileEvidence.length === 0 ? (
                    <div className="profile-hit">
                      <span className="profile-dot profile-dot-muted" aria-hidden="true" />
                      <span className="profile-status-text">Not confirmed by materials</span>
                      <Link
                        className="review-link"
                        to={`/spaces/${spaceId}/compare?report=${reportId}&skill=${skill.skill_id}`}
                      >
                        Review <Icon name="external" size={11} />
                      </Link>
                    </div>
                  ) : (
                    <>
                      {primary && renderEvidence(primary)}
                      {majorProfile.length > 1 && (
                        <details key={primary.evidence_id} className="extra-evidence">
                          <summary>{majorProfile.length - 1} more {majorProfile.length === 2 ? "quote" : "quotes"}</summary>
                          {majorProfile.slice(1).map(renderEvidence)}
                        </details>
                      )}
                      {minorProfile.map((item) => {
                        const profileSource = sources.find((s) => s.id === item.source_id) ?? evidence.data?.extraSources.get(item.source_id);
                        const profileParts = titleParts(
                          profileSource?.title ?? item.source_title ?? kindLabel(item.source_kind),
                          profileSource?.current_version?.metadata,
                        );
                        const revision =
                          profileSource?.current_version?.id === item.version_id
                            ? profileSource.current_version.revision
                            : undefined;
                        const sourceLabel = `${profileParts.primary}${revision ? ` · v${revision}` : " · Saved excerpt"}`;
                        return (
                          <div className="profile-minor-row" key={item.evidence_id}>
                            <span className="profile-dot profile-dot-muted" aria-hidden="true" />
                            <span className="profile-minor-source">{sourceLabel}</span>
                            <span className="profile-status-text">{classificationLabel(item.classification)}</span>
                          </div>
                        );
                      })}
                      {lostCount > 0 && (
                        <p className="muted">{lostCount} {lostCount === 1 ? "excerpt" : "excerpts"} deleted after this report</p>
                      )}
                    </>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function SourceDetailPane({
  spaceId,
  sourceId,
  tab,
  onTab,
  sources,
  selectedSource,
  onChanged,
  onSourceDeleted,
  onNotice,
  onSelectSource,
  prevId,
  nextId,
  onBack,
}: {
  spaceId: string;
  sourceId: string;
  tab: TabKey;
  onTab: (tab: TabKey) => void;
  sources: Source[];
  selectedSource?: Source;
  onChanged: () => void;
  onSourceDeleted: (result: { deleted_at: string; source_id: string }) => void;
  onNotice: (message: string) => void;
  onSelectSource: (sourceId: string | null) => void;
  prevId: string | null;
  nextId: string | null;
  onBack?: () => void;
}) {
  const tombstone = selectedSource?.deleted_at
    ? selectedSource
    : sources.find((item) => item.id === sourceId && item.deleted_at);
  const detail = useResource<SourceDetail>(
    (signal) =>
      tombstone ? Promise.resolve(null as unknown as SourceDetail) : api.getSource(spaceId, sourceId, signal),
    [spaceId, sourceId, tombstone?.deleted_at],
  );
  const [importVersionOpen, setImportVersionOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const jobTracker = useJobTracker();

  useEffect(() => {
    setActionError(null);
    jobTracker.track(null);
  }, [sourceId]);

  const source = detail.data;
  const state = source ? sourceState(source) : null;
  const parts = source ? titleParts(source.title, source.current_version?.metadata) : { primary: "", secondary: null };

  const reloadAll = useCallback(() => {
    detail.reload();
    onChanged();
  }, [detail, onChanged]);

  useEffect(() => {
    if (!source) return;
    const job = source.latest_job;
    if (job && !isTerminalJob(job) && jobTracker.job?.job_id !== job.job_id) {
      jobTracker.track(job, () => {
        reloadAll();
      });
    }
  }, [source, jobTracker, reloadAll]);

  const toggleExcluded = async () => {
    if (!source) return;
    setBusy(true);
    setActionError(null);
    try {
      await api.patchSource(spaceId, source.id, { excluded: !source.excluded });
      onNotice(source.excluded ? "Source included in search and reports" : "Source excluded from search and reports");
      reloadAll();
    } catch (caught) {
      setActionError(caught);
    } finally {
      setBusy(false);
    }
  };

  const toggleArchived = async () => {
    if (!source) return;
    setBusy(true);
    setActionError(null);
    try {
      const archive = source.archived_at === null;
      await api.patchSource(spaceId, source.id, { archived: archive });
      onNotice(archive ? "Source archived" : "Source restored from archive");
      reloadAll();
    } catch (caught) {
      setActionError(caught);
    } finally {
      setBusy(false);
    }
  };

  const backButton = onBack ? (
    <button type="button" className="btn btn-secondary btn-small detail-back" onClick={onBack}>
      <Icon name="arrowLeft" size={14} /> Back to list
    </button>
  ) : null;
  if (tombstone) {
    return (
      <div className="detail-pane-inner">
        {backButton}
        <div className="detail-head">
          <div className="detail-head-mark" aria-hidden="true">
            <SourceGlyph label="deleted" size={30} />
          </div>
          <div className="detail-head-copy">
            <h1 data-ugc>Deleted source</h1>
            <p className="detail-meta">{kindLabel(tombstone.kind)} · content purged</p>
          </div>
          <div className="detail-head-badges">
            <Badge tone="danger">Deleted</Badge>
          </div>
        </div>
        <div className="detail-tab-body">
          <EmptyState
            icon="trash"
            title="Source deleted"
            message={`Deleted ${formatDateTime(tombstone.deleted_at)}. Stored content, versions and chunks were purged and only this tombstone remains`}
          />
        </div>
      </div>
    );
  }
  if (detail.error || !source) {
    return (
      <div className="detail-pane-inner">
        {backButton}
        {detail.error ? (
          <ErrorState error={detail.error} onRetry={detail.reload} title="Source could not be loaded" />
        ) : <LoadingState label="Loading source" rows={6} />}
      </div>
    );
  }

  const deleted = Boolean(source.deleted_at);
  const markLabel = deleted ? "deleted" : (parts.secondary ?? parts.primary);
  const postedDate =
    typeof source.current_version?.metadata?.posted_at === "string"
      ? source.current_version.metadata.posted_at
      : null;
  const workMode =
    typeof source.current_version?.metadata?.work_mode === "string"
      ? source.current_version.metadata.work_mode.replace(/^./, (character) => character.toUpperCase())
      : null;
  const metaLine = deleted
    ? `Deleted ${formatDateTime(source.deleted_at)}`
    : source.kind === "vacancy"
      ? [parts.secondary, workMode, formatShortDate(postedDate ?? source.updated_at)].filter(Boolean).join(" · ")
      : `${kindLabel(source.kind)} · ${formatShortDate(postedDate ?? source.updated_at)}`;

  return (
    <div className="detail-pane-inner">
      {backButton}
      <div className="detail-head">
        <div className="detail-head-mark" aria-hidden="true">
          <SourceGlyph label={markLabel} size={30} />
        </div>
        <div className="detail-head-copy">
          <h1 data-ugc>{deleted ? "Deleted source" : parts.primary}</h1>
          <p className="detail-meta" data-ugc>
            {metaLine}
          </p>
        </div>
        <div className="detail-head-badges">
          {source.excluded && !deleted ? <Badge tone="caution">Excluded</Badge> : null}
          {source.archived_at && !deleted ? <Badge tone="neutral">Archived</Badge> : null}
          {deleted ? <Badge tone="danger">Deleted</Badge> : null}
          {!deleted && state && state.key !== "ready" ? (
            <Badge tone={state.key === "failed" ? "danger" : state.key === "cancelled" ? "neutral" : "info"}>
              {state.label}
            </Badge>
          ) : null}
        </div>
      </div>

      {!deleted && state && state.key === "failed" ? (
        <div className="inline-alert inline-alert-danger" role="alert">
          <strong>{errorLabel(state.errorCode, state.detail)}</strong>
          {state.retryable ? <span>Processing can be retried while attempts remain</span> : <span>This source was not indexed</span>}
        </div>
      ) : null}
      {actionError ? <ErrorState error={actionError} title="Action failed" /> : null}

      {deleted ? (
        <div className="detail-tab-body">
          <EmptyState
            icon="trash"
            title="Source deleted"
            message={`Deleted ${formatDateTime(source.deleted_at)}. Stored content, versions and chunks were purged and only this tombstone remains`}
          />
        </div>
      ) : (
        <>
          <div className="tabs" role="tablist" aria-label="Source detail">
            {(["overview", "evidence", "source"] as TabKey[]).map((item) => (
              <button
                key={item}
                type="button"
                role="tab"
                id={`tab-${item}`}
                aria-selected={tab === item}
                aria-controls={`panel-${item}`}
                className={tab === item ? "tab tab-active" : "tab"}
                onClick={() => onTab(item)}
              >
                {item === "overview" ? "Overview" : item === "evidence" ? "Evidence" : "Source"}
              </button>
            ))}
          </div>

          {tab === "overview" ? (
            <div className="detail-tab-body" role="tabpanel" id="panel-overview" aria-labelledby="tab-overview">
              <div className="source-actions">
                <button type="button" className="btn btn-secondary btn-small" onClick={() => setImportVersionOpen(true)}>
                  <Icon name="upload" size={14} /> Upload new version
                </button>
                <button type="button" className="btn btn-secondary btn-small" onClick={() => void toggleExcluded()} disabled={busy}>
                  {source.excluded ? "Include in search" : "Exclude from search"}
                </button>
                <button type="button" className="btn btn-secondary btn-small" onClick={() => void toggleArchived()} disabled={busy}>
                  {source.archived_at ? "Restore from archive" : "Archive source"}
                </button>
                <button type="button" className="btn btn-danger-ghost btn-small" onClick={() => setDeleteOpen(true)}>
                  <Icon name="trash" size={14} /> Delete source
                </button>
              </div>

              {source.latest_job ? (
                <section className="detail-block">
                  <h3>Latest job</h3>
                  <JobStatusLine
                    job={source.latest_job}
                    timedOut={jobTracker.timedOut}
                    error={jobTracker.error}
                    onRefresh={jobTracker.refresh}
                    onRetry={() => void jobTracker.retry().then(reloadAll).catch(setActionError)}
                  />
                  <p className="meta-note">
                    Operation {source.latest_job.operation} · attempt {source.latest_job.attempt} of {source.latest_job.max_attempts} · updated{" "}
                    {formatDateTime(source.latest_job.updated_at)}
                  </p>
                </section>
              ) : null}

              <section className="detail-block">
                <h3>Source facts</h3>
                <dl className="facts-grid">
                  <div>
                    <dt>Kind</dt>
                    <dd>{kindLabel(source.kind)}</dd>
                  </div>
                  <div>
                    <dt>Current revision</dt>
                    <dd>{source.current_version ? `v${source.current_version.revision}` : "—"}</dd>
                  </div>
                  <div>
                    <dt>Pages</dt>
                    <dd>{source.current_version ? formatNumber(source.current_version.page_count) : "—"}</dd>
                  </div>
                  <div>
                    <dt>Content hash</dt>
                    <dd className="mono">{formatHash(source.current_version?.content_hash, 12)}</dd>
                  </div>
                  <div>
                    <dt>Created</dt>
                    <dd>{formatLongDate(source.created_at)}</dd>
                  </div>
                  <div>
                    <dt>Updated</dt>
                    <dd>{formatLongDate(source.updated_at)}</dd>
                  </div>
                  {source.source_uri ? (
                    <div className="fact-wide">
                      <dt>Source reference</dt>
                      <dd className="break-all" data-ugc>
                        {source.source_uri}
                      </dd>
                    </div>
                  ) : null}
                </dl>
              </section>

              <section className="detail-block">
                <div className="block-head">
                  <h3>Versions</h3>
                  <span className="meta-note">{source.versions_total} total</span>
                </div>
                <ul className="version-list">
                  {source.versions.map((version) => (
                    <li key={version.id} className="version-row">
                      <span className="version-number">v{version.revision}</span>
                      <span className="version-main">
                        <span data-ugc>{version.title}</span>
                        <span className="meta-note">
                          {formatDateTime(version.created_at)} · {formatNumber(version.page_count)} {pluralize(version.page_count, "page")} ·{" "}
                          <span className="mono">{formatHash(version.content_hash, 10)}</span>
                        </span>
                      </span>
                      {version.id === source.current_version_id ? <Badge tone="info">Current</Badge> : null}
                    </li>
                  ))}
                </ul>
              </section>

              <section className="detail-block">
                <div className="block-head">
                  <h3>Content preview</h3>
                  {source.current_content ? (
                    <button type="button" className="link-button" onClick={() => onTab("source")}>
                      Open full source
                    </button>
                  ) : null}
                </div>
                {source.current_content ? (
                  <pre className="content-preview" data-ugc>
                    {excerpt(source.current_content, 1400)}
                  </pre>
                ) : (
                  <div className="inline-alert inline-alert-caution">
                    <span>
                      {state?.detail ?? "No published content is available for this source"}
                    </span>
                  </div>
                )}
              </section>
            </div>
          ) : null}

          {tab === "evidence" ? (
            <div role="tabpanel" id="panel-evidence" aria-labelledby="tab-evidence">
              <EvidencePanel spaceId={spaceId} source={source} sources={sources} />
            </div>
          ) : null}

          {tab === "source" ? (
            <div className="detail-tab-body" role="tabpanel" id="panel-source" aria-labelledby="tab-source">
              {source.current_content ? (
                <pre className="document-content" data-ugc>
                  {source.current_content}
                </pre>
              ) : (
                <EmptyState
                  icon="file"
                  title="No published content"
                  message={state?.detail ?? "The latest job has not published readable text for this source"}
                />
              )}
            </div>
          ) : null}
        </>
      )}

      <footer className="detail-footer">
        <button
          type="button"
          className="footer-nav-btn"
          disabled={!prevId}
          onClick={() => prevId && onSelectSource(prevId)}
        >
          <Icon name="arrowLeft" size={13} /> Previous <Keycap>K</Keycap>
        </button>
        <button
          type="button"
          className="footer-nav-btn"
          disabled={!nextId}
          onClick={() => nextId && onSelectSource(nextId)}
        >
          <Icon name="arrowRight" size={13} /> Next <Keycap>J</Keycap>
        </button>
      </footer>

      <VersionDialog
        open={importVersionOpen}
        onClose={() => setImportVersionOpen(false)}
        spaceId={spaceId}
        source={source}
        onPublished={() => {
          setImportVersionOpen(false);
          onNotice("New version published");
          reloadAll();
        }}
      />
      <DeleteDialog
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        spaceId={spaceId}
        source={source}
        onDeleted={(result) => {
          setDeleteOpen(false);
          onSourceDeleted(result);
          onChanged();
          onSelectSource(null);
          onNotice(`Source deleted at ${formatDateTime(result.deleted_at)}. Content and versions were purged`);
        }}
      />
    </div>
  );
}

export function MaterialsPage() {
  const { spaceId = "" } = useParams();
  const [search, setSearch] = useSearchParams();
  const kindRaw = search.get("kind");
  const kind = kindRaw && (DOCUMENT_KINDS as string[]).includes(kindRaw) ? (kindRaw as DocumentKind) : undefined;
  const view = search.get("view") ?? "";
  const includeArchived = view === "archived";
  const offset = Math.max(0, Number.parseInt(search.get("offset") ?? "0", 10) || 0);
  const sourceId = search.get("source") ?? "";
  const tabRaw = search.get("tab");
  const tab: TabKey = tabRaw === "evidence" || tabRaw === "source" ? tabRaw : "overview";

  const [filterOpen, setFilterOpen] = useState(false);
  const showExcluded = search.get("excluded") !== "hide";
  const sortDir = search.get("sort") === "asc" ? "asc" : "desc";
  const [importOpen, setImportOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [deletedNow, setDeletedNow] = useState<Record<string, string>>({});

  const listKey = JSON.stringify([spaceId, kind, includeArchived, showExcluded, sortDir, offset]);
  const result = useResource<SourceList & { listKey: string }>(
    (signal) =>
      api.listSources(
        spaceId,
        { kind, archived_only: includeArchived, include_deleted: true, updated_order: sortDir,
          hide_excluded: !showExcluded, limit: 50, offset },
        signal,
      ).then((page) => ({ ...page, listKey })),
    [listKey],
  );
  const list = result.data && result.data.listKey !== listKey ? { ...result, data: null } : result;
  const allSources = useResource<SourceList>(
    (signal) => api.listSources(spaceId, { limit: 50, offset: 0 }, signal),
    [spaceId],
  );

  const updateQuery = useCallback(
    (changes: Record<string, string | null>) => {
      const next = new URLSearchParams(search);
      for (const [key, value] of Object.entries(changes)) {
        if (value === null || value === "") next.delete(key);
        else next.set(key, value);
      }
      setSearch(next, { replace: true });
    },
    [search, setSearch],
  );

  const activeJob = useMemo(() => {
    const jobs = (list.data?.items ?? []).map((item) => item.latest_job).filter((item): item is Job => Boolean(item));
    return jobs.find((item) => !isTerminalJob(item)) ?? null;
  }, [list.data]);

  useEffect(() => {
    if (!activeJob) return;
    const controller = new AbortController();
    let active = true;
    const jobId = activeJob.job_id;
    const run = async () => {
      try {
        await pollUntil({
          fetch: (signal) => api.getJob(jobId, signal),
          isTerminal: (value) => isTerminalJob(value),
          signal: controller.signal,
          onUpdate: () => {
            if (active) list.reload();
          },
          initialMs: 700,
          maxMs: 4000,
          timeoutMs: 180000,
        });
        if (active) {
          list.reload();
          allSources.reload();
        }
      } catch (caught) {
        if (!active || isAbortError(caught)) return;
        if (caught instanceof PollTimeoutError) {
          setNotice("A source is still processing. Refresh to check again");
        }
      }
    };
    void run();
    return () => {
      active = false;
      controller.abort();
    };
  }, [activeJob?.job_id]);

  const items = useMemo(() => {
    const raw = (list.data?.items ?? []).map((source) =>
      !source.deleted_at && deletedNow[source.id]
        ? { ...source, deleted_at: deletedNow[source.id] }
        : source,
    );
    return raw;
  }, [list.data, deletedNow]);

  const selectableIds = useMemo(() => items.map((item) => item.id), [items]);
  const currentIndex = selectableIds.indexOf(sourceId);
  const prevId = currentIndex > 0 ? selectableIds[currentIndex - 1] : null;
  const nextId = currentIndex >= 0 && currentIndex < selectableIds.length - 1 ? selectableIds[currentIndex + 1] : null;

  useEffect(() => {
    if (sourceId || list.loading || list.error || window.matchMedia("(max-width: 900px)").matches) return;
    if (items.length === 0) return;
    const first = items[0];
    const next = new URLSearchParams(search);
    next.set("source", first.id);
    next.set("tab", "overview");
    setSearch(next, { replace: true });
  }, [items, sourceId, search, setSearch, list.loading, list.error]);

  const selectSource = useCallback(
    (id: string | null) => {
      setNotice(null);
      setFilterOpen(false);
      updateQuery({ source: id, tab: id ? "overview" : null });
    },
    [updateQuery],
  );

  const keyHandler = useCallback(
    (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return;
      if (isEditableTarget(event.target)) return;
      const key = event.key.toLowerCase();
      if (key !== "j" && key !== "k") return;
      if (selectableIds.length === 0) return;
      event.preventDefault();
      let index = selectableIds.indexOf(sourceId);
      if (index < 0) index = 0;
      else index = key === "j" ? Math.min(selectableIds.length - 1, index + 1) : Math.max(0, index - 1);
      const target = selectableIds[index];
      if (target) {
        setNotice(null);
        updateQuery({ source: target, tab: "overview" });
      }
    },
    [selectableIds, sourceId, updateQuery],
  );

  useEffect(() => {
    window.addEventListener("keydown", keyHandler);
    return () => window.removeEventListener("keydown", keyHandler);
  }, [keyHandler]);

  const total = list.data?.pagination.total ?? 0;
  const allItems = allSources.data?.items ?? [];
  const starterUris = new Set(STARTER_SOURCES.map((starter) => starter.source_uri));
  const presentStarterUris = new Set(
    allItems
      .map((source) => source.source_uri)
      .filter((uri): uri is string => Boolean(uri)),
  );
  const missingStarters = STARTER_SOURCES.filter((starter) => !presentStarterUris.has(starter.source_uri));
  const onlyTrainingSources = allItems.every(
    (source) => Boolean(source.source_uri && starterUris.has(source.source_uri)),
  );
  const visibleStarters = kind
    ? missingStarters.filter((starter) => starter.kind === kind)
    : missingStarters;
  const showStarterPanel = Boolean(
    allSources.data && !includeArchived && onlyTrainingSources && visibleStarters.length > 0,
  );
  const centerTitle = kind ? kindPlural(kind) : "Materials";
  const activeTab: TabKey = tab;

  const onImported = (job: Job) => {
    setImportOpen(false);
    setNotice("Source imported and indexed");
    list.reload();
    allSources.reload();
    if (job.source_id) {
      updateQuery({ source: job.source_id, tab: "overview" });
    }
  };

  const onStarterAdded = (newSourceId: string, starter: StarterSource) => {
    setNotice(`Added training source ${titleParts(starter.title).primary}`);
    list.reload();
    allSources.reload();
    updateQuery({ source: newSourceId, tab: "overview" });
  };

  const listPane = (
    <div className="list-pane-inner">
      {filterOpen ? (
        <div className="filter-panel" id="source-filter-panel" aria-label="Source filters">
          <div className="field">
            <label htmlFor="filter-kind">Kind</label>
            <select
              id="filter-kind"
              value={kind ?? ""}
              onChange={(event) => {
                updateQuery({ kind: event.target.value || null, source: null, tab: null, offset: null });
              }}
            >
              <option value="">All kinds</option>
              {DOCUMENT_KINDS.map((item) => (
                <option key={item} value={item}>
                  {kindLabel(item)}
                </option>
              ))}
            </select>
          </div>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(event) => updateQuery({ view: event.target.checked ? "archived" : null, source: null, tab: null, offset: null })}
            />
            <span>Archived only</span>
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={showExcluded} onChange={(event) => updateQuery({ excluded: event.target.checked ? null : "hide", offset: null })} />
            <span>Show excluded</span>
          </label>
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setFilterOpen(false);
              updateQuery({ kind: null, view: null, source: null, tab: null, offset: null, excluded: null, sort: null });
            }}
          >
            Reset filters
          </button>
        </div>
      ) : null}

      <div className="list-count-line">
        <span className="list-count">
          {list.data
            ? `${formatNumber(items.length)} ${pluralize(items.length, "item")}`
            : "Loading"}
        </span>
        <button
          type="button"
          className="sort-toggle"
          onClick={() => updateQuery({ sort: sortDir === "desc" ? "asc" : null, offset: null })}
          aria-label={`Sort by updated ${sortDir === "desc" ? "descending" : "ascending"}`}
        >
          Updated <Icon name="chevronDown" size={12} className={sortDir === "asc" ? "sort-arrow sort-arrow-asc" : "sort-arrow"} />
        </button>
      </div>

      {list.loading && !list.data ? (
        <LoadingState label="Loading sources" rows={7} />
      ) : list.error ? (
        <ErrorState error={list.error} onRetry={list.reload} title="Sources could not be loaded" />
      ) : (
        <>
          {showStarterPanel ? (
            <div className="starter-panel">
              <div className="starter-head">
                <h2>Training sources</h2>
                <p>
                  {allItems.length === 0
                    ? "This space is empty. Add three synthetic sources to try the path from import to a cited answer"
                    : "Add the remaining synthetic sources to complete the starter set"}
                </p>
              </div>
              {visibleStarters.map((starter) => (
                <StarterRow key={starter.key} starter={starter} spaceId={spaceId} onAdded={onStarterAdded} />
              ))}
            </div>
          ) : null}
          {items.length === 0 ? (
            showStarterPanel ? null : (
              <EmptyState
                icon="materials"
                title={includeArchived ? "No archived sources" : "No sources in this view"}
                message="Adjust the kind, archive or excluded filters, or import a new source"
                action={
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => updateQuery({ kind: null, view: null, source: null, tab: null, offset: null, excluded: null, sort: null })}
                  >
                    Clear filters
                  </button>
                }
              />
            )
          ) : (
            <div className="source-list" role="list">
              {items.map((source) => {
            const parts = titleParts(source.title, source.current_version?.metadata);
            const deleted = Boolean(source.deleted_at);
            const state = sourceState(source);
            const selected = source.id === sourceId;
            const subtitle = deleted
              ? `${kindLabel(source.kind)} · content purged`
              : (parts.secondary ?? kindLabel(source.kind));
            const date = deleted ? source.deleted_at : source.updated_at;
            const showState = !deleted && state.key !== "ready";
            return (
              <button
                key={source.id}
                type="button"
                role="listitem"
                className={selected ? "source-row source-row-active" : "source-row"}
                onClick={() => selectSource(source.id)}
                aria-pressed={selected}
              >
                <span className="source-row-mark" aria-hidden="true">
                  <SourceGlyph label={deleted ? "deleted" : (parts.secondary ?? parts.primary)} size={26} />
                </span>
                <span className="source-row-main">
                  <span className="source-row-title" data-ugc>
                    {deleted ? "Deleted source" : parts.primary}
                    {source.excluded && !deleted ? <span className="row-flag">Excluded</span> : null}
                    {source.archived_at && !deleted ? <span className="row-flag">Archived</span> : null}
                  </span>
                  <span className="source-row-sub" data-ugc>
                    {subtitle}
                  </span>
                </span>
                <span className="source-row-side">
                  <span className="source-row-date">{formatShortDate(date)}</span>
                  {deleted ? <span className="row-status row-status-danger">Deleted</span> : null}
                  {showState ? (
                    <span className={state.key === "failed" ? "row-status row-status-danger" : "row-status"}>
                      {state.key === "failed" ? "Needs attention" : state.label}
                    </span>
                  ) : null}
                </span>
              </button>
            );
          })}
            </div>
          )}
        </>
      )}

      {list.data && total > 50 ? (
        <div className="pagination list-pagination" role="navigation" aria-label="Source pages">
          <button
            type="button"
            className="btn btn-secondary btn-small"
            disabled={offset === 0}
            onClick={() => updateQuery({ offset: offset > 0 ? String(Math.max(0, offset - 50)) : null })}
          >
            Previous
          </button>
          <span className="pagination-info">
            {offset + 1}-{Math.min(offset + 50, total)} of {total}
          </span>
          <button
            type="button"
            className="btn btn-secondary btn-small"
            disabled={offset + 50 >= total}
            onClick={() => updateQuery({ offset: String(offset + 50) })}
          >
            Next
          </button>
        </div>
      ) : null}
    </div>
  );

  return (
    <AppFrame
      centerTitle={centerTitle}
      centerTools={
        <>
          <button
            type="button"
            className={filterOpen ? "icon-btn icon-btn-active" : "icon-btn"}
            aria-label="Filter sources"
            aria-expanded={filterOpen}
            aria-controls="source-filter-panel"
            onClick={() => {
              if (sourceId && window.matchMedia("(max-width: 900px)").matches) {
                selectSource(null);
                setFilterOpen(true);
              } else {
                setFilterOpen((value) => !value);
              }
            }}
          >
            <Icon name="filter" size={16} />
          </button>
          <button
            type="button"
            className="icon-btn"
            aria-label="Import source"
            onClick={() => setImportOpen(true)}
          >
            <Icon name="plus" size={17} />
          </button>
        </>
      }
      breadcrumb={
        <span>
          Materials <span className="crumb-sep">/</span>{" "}
          <span className="crumb-current">{kind ? kindPlural(kind) : "All sources"}</span>
        </span>
      }
      detailTools={sourceId ? (
        <button type="button" className="icon-btn" title="Copy view link" aria-label="Copy view link"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(window.location.href);
              setNotice("View link copied");
            } catch {
              setNotice("Copy the link from the address bar");
            }
          }}>
          <Icon name="link" size={18} />
        </button>
      ) : null}
      listPane={listPane}
      mobileDetailOpen={Boolean(sourceId)}
      onRefresh={() => {
        list.reload();
        allSources.reload();
      }}
    >
      {notice ? (
        <div className="detail-notice" role="status">
          <span>{notice}</span>
          <button type="button" className="icon-btn" aria-label="Dismiss notice" onClick={() => setNotice(null)}>
            <Icon name="x" size={13} />
          </button>
        </div>
      ) : null}
      {sourceId ? (
        <SourceDetailPane
          key={sourceId}
          spaceId={spaceId}
          sourceId={sourceId}
          tab={activeTab}
          onTab={(nextTab) => updateQuery({ tab: nextTab })}
          sources={allSources.data?.items ?? items}
          selectedSource={items.find((item) => item.id === sourceId) ?? allSources.data?.items.find((item) => item.id === sourceId)}
          onChanged={() => {
            list.reload();
            allSources.reload();
          }}
          onSourceDeleted={(result) => {
            setDeletedNow((current) => ({ ...current, [result.source_id]: result.deleted_at }));
          }}
          onNotice={(message) => setNotice(message)}
          onSelectSource={selectSource}
          prevId={prevId}
          nextId={nextId}
          onBack={() => selectSource(null)}
        />
      ) : list.loading && !list.data ? (
        <LoadingState label="Loading source detail" rows={5} />
      ) : (
        <EmptyState
          icon="materials"
          title={items.length === 0 ? "No source selected" : "Select a source"}
          message={
            items.length === 0
              ? "Import a source or add one of the three training sources from the list"
              : "Choose a row in the list to read its content, versions and evidence"
          }
        />
      )}
      {createPortal(
        <ImportDialog
          open={importOpen}
          onClose={() => setImportOpen(false)}
          spaceId={spaceId}
          defaultKind={kind ?? "vacancy"}
          onImported={onImported}
        />,
        document.body,
      )}
    </AppFrame>
  );
}
