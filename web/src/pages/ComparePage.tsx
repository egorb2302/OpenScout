import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { api, ApiError, makeIdempotencyKey } from "../api/client";
import type {
  AlternativeGroup,
  CareerLanguage,
  CareerPriority,
  CareerReport,
  CareerReportList,
  CareerWorkMode,
  Requirement,
  SkillDetail,
  SkillMatrix,
} from "../api/types";
import { AppFrame } from "../shell/Sidebar";
import { Badge, EmptyState, ErrorState, LoadingState } from "../components/States";
import { Icon } from "../components/Icon";
import { useResource } from "../lib/hooks";
import { IdempotencyKeeper } from "../lib/latest";
import { stableStringify } from "../lib/filters";
import {
  classificationLabel,
  formatIsoDate,
  formatLongDate,
  formatNumber,
  formatShare,
  kindLabel,
  pluralize,
  priorityLabel,
  profileStatusLabel,
  reportFilterSummary,
  safeFilenamePart,
  sampleSummary,
} from "../lib/format";
import { describeError } from "../lib/errors";

type SortKey =
  | "skill"
  | "required"
  | "preferred"
  | "ambiguous"
  | "conflicts"
  | "review"
  | "profile";

const SORT_COLUMNS: Array<{ key: SortKey; label: string; numeric: boolean }> = [
  { key: "skill", label: "Skill", numeric: false },
  { key: "required", label: "Required", numeric: true },
  { key: "preferred", label: "Preferred", numeric: true },
  { key: "ambiguous", label: "Ambiguous", numeric: true },
  { key: "conflicts", label: "Conflicts", numeric: true },
  { key: "review", label: "Review required", numeric: true },
  { key: "profile", label: "Profile status", numeric: false },
];

function compareNullable(
  left: number | null,
  right: number | null,
  direction: "asc" | "desc",
  tieLeft: number,
  tieRight: number,
): number {
  if (left === null && right === null) {
    if (tieLeft !== tieRight) return direction === "asc" ? tieLeft - tieRight : tieRight - tieLeft;
    return 0;
  }
  if (left === null) return 1;
  if (right === null) return -1;
  if (left === right) {
    if (tieLeft !== tieRight) return direction === "asc" ? tieLeft - tieRight : tieRight - tieLeft;
    return 0;
  }
  return direction === "asc" ? left - right : right - left;
}

function sortSkills(skills: SkillMatrix[], key: SortKey, direction: "asc" | "desc"): SkillMatrix[] {
  const copy = [...skills];
  copy.sort((a, b) => {
    let result = 0;
    if (key === "skill") {
      result = a.skill_label.localeCompare(b.skill_label);
      if (direction === "desc") result = -result;
    } else if (key === "required") {
      result = compareNullable(a.required_share, b.required_share, direction, a.required_count, b.required_count);
    } else if (key === "preferred") {
      result = compareNullable(a.preferred_share, b.preferred_share, direction, a.preferred_count, b.preferred_count);
    } else if (key === "ambiguous") {
      result = compareNullable(
        a.ambiguous_share,
        b.ambiguous_share,
        direction,
        a.ambiguous_count,
        b.ambiguous_count,
      );
    } else if (key === "conflicts") {
      result = direction === "asc" ? a.conflict_count - b.conflict_count : b.conflict_count - a.conflict_count;
    } else if (key === "review") {
      result =
        direction === "asc"
          ? a.review_required_mentions - b.review_required_mentions
          : b.review_required_mentions - a.review_required_mentions;
    } else {
      result = a.profile_status.localeCompare(b.profile_status);
      if (direction === "desc") result = -result;
    }
    if (result !== 0) return result;
    const shareOrder = compareNullable(
      a.required_share,
      b.required_share,
      "desc",
      a.required_count,
      b.required_count,
    );
    if (shareOrder !== 0) return shareOrder;
    return a.skill_label.localeCompare(b.skill_label);
  });
  return copy;
}

function toggleValue<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

function Accordion({
  title,
  meta,
  open,
  onToggle,
  children,
}: {
  title: string;
  meta: string;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  const panelId = `acc-${title.replace(/[^A-Za-z0-9]+/g, "-").toLowerCase()}`;
  return (
    <div className="collapsible">
      <button
        type="button"
        className="collapsible-head"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={onToggle}
      >
        <Icon name={open ? "chevronDown" : "chevronRight"} size={14} />
        <span className="collapsible-title">{title}</span>
        <span className="collapsible-meta">{meta}</span>
      </button>
      <div className={open ? "collapsible-panel collapsible-panel-open" : "collapsible-panel"} id={panelId}>
        <div className="collapsible-inner">{children}</div>
      </div>
    </div>
  );
}

function EvidenceQuote({
  quote,
  priority,
  alternativeIndex,
  groupId,
  reviewRequired,
}: {
  quote: string | null;
  priority: string;
  alternativeIndex: number | null;
  groupId: string | null;
  reviewRequired: boolean;
}) {
  if (!quote) return <p className="muted">Evidence deleted after this report</p>;
  return (
    <blockquote className="evidence-quote" data-ugc>
      <span className="evidence-quote-text">{quote}</span>
      <span className="evidence-quote-meta">
        {priorityLabel(priority)}
        {alternativeIndex !== null ? ` · alternative ${alternativeIndex + 1}` : ""}
        {groupId ? " · alternative group" : ""}
        {reviewRequired ? " · review required" : ""}
      </span>
    </blockquote>
  );
}

function RequirementRow({
  requirement,
  onSaved,
  onConflict,
}: {
  requirement: Requirement;
  onSaved: (message: string) => void;
  onConflict: () => void;
}) {
  const [value, setValue] = useState<CareerPriority>(
    (requirement.effective_priority as CareerPriority | null) ?? "ambiguous",
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [localMessage, setLocalMessage] = useState<string | null>(null);

  useEffect(() => {
    setValue((requirement.effective_priority as CareerPriority | null) ?? "ambiguous");
  }, [requirement.requirement_id, requirement.effective_priority, requirement.expected_version]);

  const save = async () => {
    setSaving(true);
    setError(null);
    setLocalMessage(null);
    try {
      await api.patchRequirement(requirement.requirement_id, {
        reviewer_value: value,
        expected_version: requirement.expected_version,
        expected_global_version: requirement.latest_override_version ?? null,
      });
      onSaved(
        `Saved ${priorityLabel(value).toLowerCase()} for ${requirement.skill_label} on ${requirement.employer ?? "this vacancy"}`,
      );
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "requirement_version_conflict") {
        onConflict();
      } else {
        setError(caught);
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <article className="requirement-card" aria-label={`${requirement.skill_label} on ${requirement.employer ?? "vacancy"}`}>
      <div className="requirement-head">
        <div>
          <h4>{requirement.employer ?? "Unknown employer"}</h4>
          <div className="meta-line">
            {requirement.role ?? kindLabel("vacancy")} · version {requirement.revision}
            {requirement.work_mode && requirement.work_mode !== "unspecified" ? ` · ${requirement.work_mode}` : ""}
            {requirement.posted_at ? ` · posted ${requirement.posted_at}` : ""}
          </div>
        </div>
        <div className="requirement-badges">
          <Badge tone={requirement.effective_priority === "required" ? "info" : "neutral"}>
            {priorityLabel(requirement.effective_priority)}
          </Badge>
          {requirement.priority_conflict ? <Badge tone="caution">Conflict</Badge> : null}
          {requirement.review_required ? <Badge tone="caution">Review required</Badge> : null}
          {requirement.alternative_only ? <Badge tone="neutral">Alternative only</Badge> : null}
          {requirement.override_outdated ? <Badge tone="caution">Override outdated</Badge> : null}
        </div>
      </div>

      <div className="requirement-attrs">
        <span className="label">Extracted</span>
        <span>{priorityLabel(requirement.extracted_priority)}</span>
        <span className="label">Level</span>
        <span>{requirement.extracted_level}</span>
        {requirement.conflict_priorities.length > 1 ? (
          <>
            <span className="label">Conflict priorities</span>
            <span>{requirement.conflict_priorities.map((item) => priorityLabel(item)).join(", ")}</span>
          </>
        ) : null}
        {requirement.reviewer_value ? (
          <>
            <span className="label">Manual value</span>
            <span>{priorityLabel(requirement.reviewer_value)}</span>
          </>
        ) : null}
        {requirement.latest_override_version !== null ? (
          <>
            <span className="label">Override version</span>
            <span>{requirement.latest_override_version}</span>
          </>
        ) : null}
      </div>

      <div className="requirement-evidence">
        {requirement.evidence_lost ? (
          <p className="inline-alert inline-alert-caution">Evidence for this requirement was deleted</p>
        ) : requirement.evidence.length === 0 ? (
          <p className="muted">No stored evidence quote for this requirement</p>
        ) : (
          requirement.evidence.map((evidence) => (
            <EvidenceQuote
              key={evidence.evidence_id}
              quote={evidence.quote}
              priority={evidence.priority}
              alternativeIndex={evidence.alternative_index}
              groupId={evidence.group_id}
              reviewRequired={evidence.review_required}
            />
          ))
        )}
      </div>

      {!requirement.evidence_lost ? (
        <div className="override-row">
          <label htmlFor={`override-${requirement.requirement_id}`}>Manual priority</label>
          <select
            id={`override-${requirement.requirement_id}`}
            value={value}
            onChange={(event) => setValue(event.target.value as CareerPriority)}
            disabled={saving}
          >
            <option value="required">Required</option>
            <option value="preferred">Preferred</option>
            <option value="ambiguous">Ambiguous</option>
          </select>
          <button type="button" className="btn btn-secondary btn-small" onClick={save} disabled={saving}>
            {saving ? "Saving" : "Save override"}
          </button>
          {localMessage ? (
            <span className="status-text" role="status">
              {localMessage}
            </span>
          ) : null}
          {error ? (
            <span className="field-error" role="alert">
              {describeError(error).message}
            </span>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

function SkillDrawer({
  reportId,
  skillId,
  onClose,
  onChanged,
}: {
  reportId: string;
  skillId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const pageSize = 25;
  const detail = useResource<SkillDetail>(
    (signal) => api.getSkillDetail(reportId, skillId, pageSize, offset, signal),
    [reportId, skillId, offset],
  );

  useEffect(() => {
    setOffset(0);
    setNotice(null);
    setConflict(false);
  }, [reportId, skillId]);

  const handleSaved = (message: string) => {
    setConflict(false);
    setNotice(message);
    detail.reload();
    onChanged();
  };

  const handleConflict = () => {
    setConflict(true);
    setNotice(null);
    detail.reload();
    onChanged();
  };

  return (
    <aside className="skill-drawer" aria-label="Skill detail">
      <div className="skill-drawer-head">
        <div>
          <h3 data-ugc>{detail.data?.skill.skill_label ?? skillId}</h3>
          {detail.data ? (
            <p className="meta-line">
              {formatNumber(detail.data.skill.required_count)} required · {formatShare(detail.data.skill.required_share)} ·
              {" "}
              {formatNumber(detail.data.skill.preferred_count)} preferred · {" "}
              {formatNumber(detail.data.skill.ambiguous_count)} ambiguous
            </p>
          ) : null}
        </div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Close skill detail">
          <Icon name="x" size={16} />
        </button>
      </div>

      {conflict ? (
        <div className="inline-alert inline-alert-caution" role="alert">
          This requirement changed since you loaded it. The detail was refreshed; review the new version before saving again
        </div>
      ) : null}
      {notice ? (
        <div className="inline-alert inline-alert-success" role="status">
          {notice}
        </div>
      ) : null}

      {detail.loading && !detail.data ? (
        <LoadingState label="Loading skill detail" rows={4} compact />
      ) : detail.error ? (
        <ErrorState error={detail.error} onRetry={detail.reload} title="Skill detail could not be loaded" />
      ) : detail.data ? (
        <div className="skill-drawer-body">
          <section className="drawer-section">
            <h4>Profile evidence</h4>
            {detail.data.skill.profile_evidence.length === 0 ? (
              <p className="muted">Not confirmed by profile materials</p>
            ) : (
              <ul className="profile-evidence-list">
                {detail.data.skill.profile_evidence.map((item) => (
                  <li key={item.evidence_id}>
                    <div className="profile-evidence-head">
                      <span className="profile-source">{item.source_title ?? kindLabel(item.source_kind)}</span>
                      <Badge
                        tone={
                          item.classification === "learning_only"
                            ? "caution"
                            : item.classification === "resume_experience" ||
                                item.classification === "project_practice"
                              ? "success"
                              : "neutral"
                        }
                      >
                        {classificationLabel(item.classification)}
                      </Badge>
                    </div>
                    {item.quote ? (
                      <blockquote className="evidence-quote" data-ugc>
                        <span className="evidence-quote-text">{item.quote}</span>
                      </blockquote>
                    ) : (
                      <p className="muted">Evidence deleted after this report</p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="drawer-section">
            <h4>Vacancies</h4>
            {detail.data.vacancies.length === 0 ? (
              <p className="muted">No vacancies in this page</p>
            ) : (
              <div className="requirement-list">
                {detail.data.vacancies.map((requirement) => (
                  <RequirementRow
                    key={`${requirement.requirement_id}-${requirement.expected_version}`}
                    requirement={requirement}
                    onSaved={handleSaved}
                    onConflict={handleConflict}
                  />
                ))}
              </div>
            )}
            {detail.data.pagination.total > pageSize ? (
              <div className="pagination">
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - pageSize))}
                >
                  Previous
                </button>
                <span className="pagination-info">
                  {offset + 1}-{Math.min(offset + pageSize, detail.data.pagination.total)} of{" "}
                  {detail.data.pagination.total}
                </span>
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  disabled={offset + pageSize >= detail.data.pagination.total}
                  onClick={() => setOffset(offset + pageSize)}
                >
                  Next
                </button>
              </div>
            ) : null}
          </section>

          {detail.data.alternative_groups.length > 0 ? (
            <section className="drawer-section">
              <h4>Alternative groups</h4>
              {detail.data.alternative_groups.map((group) => (
                <AlternativeGroupView key={group.group_id} group={group} />
              ))}
            </section>
          ) : null}
        </div>
      ) : null}
    </aside>
  );
}

function AlternativeGroupView({ group }: { group: AlternativeGroup }) {
  return (
    <div className="alternative-group">
      <div className="meta-line">
        {priorityLabel(group.priority)} · version {group.revision} ·{" "}
        {group.skills.map((item) => item.skill_label).join(" / ")}
      </div>
      {group.evidence.map((evidence) => (
        <EvidenceQuote
          key={evidence.evidence_id}
          quote={evidence.quote}
          priority={evidence.priority}
          alternativeIndex={evidence.alternative_index}
          groupId={evidence.group_id}
          reviewRequired={evidence.review_required}
        />
      ))}
    </div>
  );
}

export function ComparePage() {
  const { spaceId = "" } = useParams();
  const [search, setSearch] = useSearchParams();
  const selectedReportId = search.get("report") ?? "";
  const selectedSkillId = search.get("skill") ?? "";
  const keeper = useRef(new IdempotencyKeeper(makeIdempotencyKey));

  const [direction, setDirection] = useState("");
  const [languages, setLanguages] = useState<CareerLanguage[]>([]);
  const [workModes, setWorkModes] = useState<CareerWorkMode[]>([]);
  const [postedFrom, setPostedFrom] = useState("");
  const [postedTo, setPostedTo] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<unknown>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [openPanels, setOpenPanels] = useState<Record<string, boolean>>({ alternatives: false, unrecognized: false, conflicts: false });
  const [sortKey, setSortKey] = useState<SortKey>("required");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");

  const reports = useResource<CareerReportList>(
    (signal) => api.listReports(spaceId, 50, 0, signal),
    [spaceId],
  );
  const report = useResource<CareerReport>(
    (signal) => (selectedReportId ? api.getReport(selectedReportId, signal) : Promise.resolve(null as unknown as CareerReport)),
    [selectedReportId],
  );

  useEffect(() => {
    if (!selectedReportId && reports.data && reports.data.items.length > 0) {
      const next = new URLSearchParams(search);
      next.set("report", reports.data.items[0].report_id);
      setSearch(next, { replace: true });
    }
  }, [selectedReportId, reports.data, search, setSearch]);

  const updateQuery = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(search);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    setSearch(next, { replace: true });
  };

  useEffect(() => {
    if (!selectedSkillId) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("dialog[open]")) return;
      event.preventDefault();
      const next = new URLSearchParams(search);
      next.delete("skill");
      setSearch(next, { replace: true });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedSkillId, search, setSearch]);

  const body = useMemo(() => {
    const payload: {
      direction?: string;
      languages?: CareerLanguage[];
      work_modes?: CareerWorkMode[];
      posted_from?: string;
      posted_to?: string;
    } = {};
    if (direction.trim()) payload.direction = direction.trim();
    if (languages.length > 0) payload.languages = [...languages];
    if (workModes.length > 0) payload.work_modes = [...workModes];
    if (postedFrom) payload.posted_from = postedFrom;
    if (postedTo) payload.posted_to = postedTo;
    return payload;
  }, [direction, languages, workModes, postedFrom, postedTo]);

  const validate = (): string | null => {
    if (direction.trim().length > 200) return "Direction must be 200 characters or fewer";
    if (postedFrom && postedTo && postedFrom > postedTo) return "Posted from must be on or before posted to";
    return null;
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const problem = validate();
    if (problem) {
      setFormError(problem);
      return;
    }
    setFormError(null);
    setSubmitError(null);
    if ((languages.includes("unspecified") && languages.length > 1) || (workModes.includes("unspecified") && workModes.length > 1)) {
      setFormError("Unspecified cannot be combined with a specific value");
      return;
    }
    const key = keeper.current.keyFor(stableStringify(body));
    setSubmitting(true);
    try {
      const created = await api.createReport(spaceId, body, key);
      reports.reload();
      updateQuery({ report: created.report_id, skill: null });
      keeper.current.reset();
    } catch (caught) {
      setSubmitError(caught);
    } finally {
      setSubmitting(false);
    }
  };

  const exportReport = async () => {
    if (!report.data) return;
    setExporting(true);
    setExportError(null);
    setExportNotice(null);
    try {
      const result = await api.exportReport(report.data.report_id);
      const blob = new Blob([result.text], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `scout-report-${safeFilenamePart(report.data.report_id)}-${formatIsoDate(report.data.created_at)}.md`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      setExportNotice(
        `Exported report dated ${formatIsoDate(report.data.created_at)} · dictionary ${report.data.dictionary_rev} · extractor ${report.data.extractor_rev} · schema ${report.data.schema_rev}`,
      );
    } catch (caught) {
      setExportError(caught);
    } finally {
      setExporting(false);
    }
  };

  const onSort = (key: SortKey) => {
    if (sortKey === key) setSortDir((value) => (value === "asc" ? "desc" : "asc"));
    else {
      setSortKey(key);
      setSortDir(key === "skill" || key === "profile" ? "asc" : "desc");
    }
  };

  const sortedSkills = useMemo(
    () => (report.data ? sortSkills(report.data.skills, sortKey, sortDir) : []),
    [report.data, sortKey, sortDir],
  );

  const items = reports.data?.items ?? [];
  const sample = report.data?.sample;
  const n = sample?.valid_unique_vacancies ?? 0;
  const reportDate = report.data ? formatIsoDate(report.data.created_at) : "";
  const activeReportName = report.data
    ? `Report ${formatLongDate(report.data.created_at)} · ${n} ${pluralize(n, "vacancy", "vacancies")}`
    : "";

  return (
    <AppFrame
      centerTitle="Compare"
      breadcrumb={<span className="crumb-current">Compare</span>}
      onRefresh={() => {
        reports.reload();
        if (selectedReportId) report.reload();
      }}
    >
      <div className="page-shell">
        <div className="page-column wide">
          <div className="page-head">
            <h1>Compare requirements</h1>
            <p className="page-lead">
              Save a dated snapshot of vacancy requirements and see which skills your materials confirm
            </p>
          </div>

          <form className="compare-form" onSubmit={submit} aria-label="Create career report">
            <div className="form-row">
              <div className="field field-grow">
                <label htmlFor="report-direction">Direction</label>
                <input
                  id="report-direction"
                  type="text"
                  value={direction}
                  maxLength={200}
                  placeholder="Optional focus such as backend or RAG"
                  onChange={(event) => setDirection(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="report-from">Posted from</label>
                <input
                  id="report-from"
                  type="date"
                  value={postedFrom}
                  onChange={(event) => setPostedFrom(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="report-to">Posted to</label>
                <input
                  id="report-to"
                  type="date"
                  value={postedTo}
                  onChange={(event) => setPostedTo(event.target.value)}
                />
              </div>
            </div>
            <div className="form-row">
              <fieldset className="field chip-field">
                <legend>Languages</legend>
                <div className="chip-row">
                  {(["en", "ru", "unspecified"] as CareerLanguage[]).map((value) => (
                    <button
                      key={value}
                      type="button"
                      className={languages.includes(value) ? "chip chip-active" : "chip"}
                      aria-pressed={languages.includes(value)}
                      onClick={() => setLanguages((current) => toggleValue(current, value))}
                    >
                      {value === "en" ? "English" : value === "ru" ? "Russian" : "Unspecified"}
                    </button>
                  ))}
                </div>
              </fieldset>
              <fieldset className="field chip-field">
                <legend>Work modes</legend>
                <div className="chip-row">
                  {(["remote", "hybrid", "onsite", "unspecified"] as CareerWorkMode[]).map((value) => (
                    <button
                      key={value}
                      type="button"
                      className={workModes.includes(value) ? "chip chip-active" : "chip"}
                      aria-pressed={workModes.includes(value)}
                      onClick={() => setWorkModes((current) => toggleValue(current, value))}
                    >
                      {value === "remote"
                        ? "Remote"
                        : value === "hybrid"
                          ? "Hybrid"
                          : value === "onsite"
                            ? "Onsite"
                            : "Unspecified"}
                    </button>
                  ))}
                </div>
              </fieldset>
              <div className="form-actions">
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  <Icon name="compare" size={15} />
                  {submitting ? "Saving report" : "Create report"}
                </button>
              </div>
            </div>
            {formError ? (
              <div className="field-error" role="alert">
                {formError}
              </div>
            ) : null}
            {submitError ? (
              <div className="form-error" role="alert">
                <span>{describeError(submitError).message}</span>
                {describeError(submitError).retryable ? (
                  <span className="muted">Retry keeps the same request key until the form changes</span>
                ) : null}
              </div>
            ) : null}
          </form>

          <section className="section-block" aria-labelledby="report-history-heading">
            <div className="section-head">
              <h2 id="report-history-heading">Saved reports</h2>
              <span className="section-meta">{items.length > 0 ? `${items.length} saved` : "None yet"}</span>
            </div>
            {reports.loading && !reports.data ? (
              <LoadingState label="Loading reports" rows={2} compact />
            ) : reports.error ? (
              <ErrorState error={reports.error} onRetry={reports.reload} title="Reports could not be loaded" />
            ) : items.length === 0 ? (
              <p className="muted">No saved reports yet. Create one above and it will stay unchanged with its own date and filters</p>
            ) : (
              <div className="report-history" role="list">
                {items.map((item) => {
                  const active = item.report_id === selectedReportId;
                  return (
                    <button
                      key={item.report_id}
                      type="button"
                      role="listitem"
                      className={active ? "report-history-item report-history-item-active" : "report-history-item"}
                      aria-pressed={active}
                      onClick={() => updateQuery({ report: item.report_id, skill: null })}
                    >
                      <span className="report-history-date">{formatIsoDate(item.created_at)}</span>
                      <span className="report-history-filters">{reportFilterSummary(item.filters).join(" · ")}</span>
                      <span className="report-history-counts">
                        {item.valid_unique_vacancies} valid · {item.duplicates_removed} duplicates removed
                        {item.evidence_lost ? " · evidence lost" : ""}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {!selectedReportId ? (
            <EmptyState
              icon="compare"
              title="No report selected"
              message="Create a report or choose a saved report to see its matrix"
            />
          ) : report.loading && !report.data ? (
            <LoadingState label="Loading report" rows={5} />
          ) : report.error ? (
            <ErrorState error={report.error} onRetry={report.reload} title="Report could not be loaded" />
          ) : report.data ? (
            <div className="report-view">
              <div className="report-head">
                <div>
                  <h2>{activeReportName}</h2>
                  <p className="meta-line">
                    Report {formatIsoDate(report.data.created_at)} · dictionary {report.data.dictionary_rev} · extractor{" "}
                    {report.data.extractor_rev} · schema {report.data.schema_rev}
                  </p>
                  <p className="meta-line">{reportFilterSummary(report.data.filters).join(" · ")}</p>
                </div>
                <div className="report-actions">
                  <button type="button" className="btn btn-secondary" onClick={exportReport} disabled={exporting}>
                    <Icon name="download" size={15} />
                    {exporting ? "Exporting" : "Export Markdown"}
                  </button>
                  <span className="meta-note">Saved date {reportDate}</span>
                </div>
              </div>
              {report.data.evidence_lost ? (
                <div className="inline-alert inline-alert-caution" role="status">
                  Some evidence was deleted after this report was saved. Lost quotes are omitted from the matrix and export
                </div>
              ) : null}
              {exportError ? (
                <ErrorState error={exportError} onRetry={exportReport} title="Export failed" retryLabel="Retry export" />
              ) : null}
              {exportNotice ? (
                <div className="inline-alert inline-alert-success" role="status">
                  {exportNotice}
                </div>
              ) : null}

              {sample ? (
                <div className="sample-grid" aria-label="Sample counts">
                  {sampleSummary(sample).map((item) => (
                    <div className="sample-cell" key={item.label}>
                      <span className="label">{item.label}</span>
                      <span className="sample-value">
                        {item.value === 0 ? `0 ${item.unit}` : formatNumber(item.value)}
                      </span>
                      <span className="meta-note">{item.note}</span>
                    </div>
                  ))}
                </div>
              ) : null}

              {n < 10 && n > 0 ? (
                <div className="inline-alert inline-alert-caution" role="status">
                  <strong>Small sample: read absolute counts, not market shares</strong>
                  <span>
                    Live sample N is {n}. Shares are shown only as arithmetic on this small set
                  </span>
                </div>
              ) : null}

              {n === 0 ? (
                <EmptyState
                  icon="compare"
                  title="No vacancies matched these filters"
                  message="This report has an empty matrix with no percentages. Adjust the filters and create a new report"
                />
              ) : (
                <section className="matrix-section" aria-labelledby="matrix-heading">
                  <div className="section-head">
                    <h3 id="matrix-heading">Skill matrix</h3>
                    <span className="section-meta">N {n} · sort by {SORT_COLUMNS.find((col) => col.key === sortKey)?.label.toLowerCase()}</span>
                  </div>
                  <div className="table-scroll matrix-scroll">
                    <table className="data-table matrix-table">
                      <thead>
                        <tr>
                          {SORT_COLUMNS.map((column) => {
                            const active = sortKey === column.key;
                            return (
                              <th
                                key={column.key}
                                scope="col"
                                aria-sort={active ? (sortDir === "asc" ? "ascending" : "descending") : "none"}
                                className={column.numeric ? "num-col" : undefined}
                              >
                                <button type="button" className="sort-button" onClick={() => onSort(column.key)}>
                                  <span>{column.label}</span>
                                  {active ? <Icon name={sortDir === "asc" ? "chevronDown" : "chevronDown"} size={12} className={sortDir === "asc" ? "sort-arrow sort-arrow-asc" : "sort-arrow"} /> : null}
                                </button>
                              </th>
                            );
                          })}
                        </tr>
                      </thead>
                      <tbody>
                        {sortedSkills.map((skill) => (
                          <tr
                            key={skill.skill_id}
                            className={skill.skill_id === selectedSkillId ? "skill-row skill-row-active" : "skill-row"}
                          >
                            <th scope="row">
                              <button
                                type="button"
                                className="skill-link"
                                onClick={() => updateQuery({ skill: skill.skill_id })}
                                aria-label={`Open ${skill.skill_label} detail`}
                              >
                                <span data-ugc>{skill.skill_label}</span>
                                {skill.review_required_mentions > 0 ? <span className="dot-caution" aria-hidden="true" /> : null}
                              </button>
                            </th>
                            <td className="num-col">
                              {skill.required_count} · {formatShare(skill.required_share)}
                            </td>
                            <td className="num-col">
                              {skill.preferred_count} · {formatShare(skill.preferred_share)}
                            </td>
                            <td className="num-col">
                              {skill.ambiguous_count} · {formatShare(skill.ambiguous_share)}
                            </td>
                            <td className="num-col">{skill.conflict_count}</td>
                            <td className="num-col">{skill.review_required_mentions}</td>
                            <td>
                              <span className={skill.profile_status === "confirmed" ? "profile-confirmed" : "profile-missing"}>
                                {profileStatusLabel(skill.profile_status)}
                              </span>
                              {skill.learning_only_count > 0 ? (
                                <span className="meta-note"> · {skill.learning_only_count} course only</span>
                              ) : null}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}

              <div className="report-panels">
                <Accordion
                  title="Alternative groups"
                  meta={`${report.data.alternative_groups.length}`}
                  open={Boolean(openPanels.alternatives)}
                  onToggle={() => setOpenPanels((current) => ({ ...current, alternatives: !current.alternatives }))}
                >
                  {report.data.alternative_groups.length === 0 ? (
                    <p className="muted">No alternative requirement groups in this report</p>
                  ) : (
                    report.data.alternative_groups.map((group) => (
                      <AlternativeGroupView key={group.group_id} group={group} />
                    ))
                  )}
                </Accordion>
                <Accordion
                  title="Unrecognized documents"
                  meta={`${report.data.unrecognized_documents.length}`}
                  open={Boolean(openPanels.unrecognized)}
                  onToggle={() => setOpenPanels((current) => ({ ...current, unrecognized: !current.unrecognized }))}
                >
                  {report.data.unrecognized_documents.length === 0 ? (
                    <p className="muted">No unrecognized documents in this report</p>
                  ) : (
                    <ul className="plain-list">
                      {report.data.unrecognized_documents.map((doc) => (
                        <li key={doc.document_id}>
                          <span data-ugc>{doc.employer ?? "Unknown employer"}</span>
                          {doc.role ? <span data-ugc> · {doc.role}</span> : null} · version {doc.revision}
                          {doc.reason ? ` · ${doc.reason}` : ""}
                        </li>
                      ))}
                    </ul>
                  )}
                </Accordion>
                <Accordion
                  title="Conflicts"
                  meta={`${report.data.conflicts.length}`}
                  open={Boolean(openPanels.conflicts)}
                  onToggle={() => setOpenPanels((current) => ({ ...current, conflicts: !current.conflicts }))}
                >
                  {report.data.conflicts.length === 0 ? (
                    <p className="muted">No priority conflicts in this report</p>
                  ) : (
                    <ul className="plain-list">
                      {report.data.conflicts.map((conflict) => (
                        <li key={conflict.requirement_id}>
                          <button
                            type="button"
                            className="link-button"
                            onClick={() => updateQuery({ skill: conflict.skill_id })}
                          >
                            {conflict.skill_label}
                          </button>{" "}
                          · version {conflict.revision} ·{" "}
                          {conflict.conflict_priorities.map((item) => priorityLabel(item)).join(" / ")}
                          {conflict.reviewer_value ? ` · manual ${priorityLabel(conflict.reviewer_value)}` : ""}
                        </li>
                      ))}
                    </ul>
                  )}
                </Accordion>
              </div>

              {selectedSkillId ? (
                <SkillDrawer
                  reportId={report.data.report_id}
                  skillId={selectedSkillId}
                  onClose={() => updateQuery({ skill: null })}
                  onChanged={report.reload}
                />
              ) : null}

              <div className="report-footer-links">
                <Link className="link-button" to={`/spaces/${spaceId}/materials?kind=vacancy`}>
                  <Icon name="materials" size={14} /> Open vacancies in Materials
                </Link>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </AppFrame>
  );
}
