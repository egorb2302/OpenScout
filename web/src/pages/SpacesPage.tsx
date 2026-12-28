import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../api/client";
import type { Workspace, WorkspaceList } from "../api/types";
import { AppFrame } from "../shell/Sidebar";
import { useAppContext } from "../shell/AppContext";
import { Dialog } from "../components/Dialog";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { Icon } from "../components/Icon";
import { useResource } from "../lib/hooks";
import { formatLongDate, pluralize } from "../lib/format";
import { describeError } from "../lib/errors";

const PAGE_SIZE = 20;

function templateLabel(template: string): string {
  if (template === "career_intelligence") return "Career Intelligence";
  if (template === "custom") return "Custom";
  return template;
}

function DeleteWorkspaceDialog({
  workspace,
  onClose,
  onDeleted,
}: {
  workspace: Workspace | null;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const [typed, setTyped] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const workspaceIdRef = useRef<string | null>(workspace?.id ?? null);

  useEffect(() => {
    workspaceIdRef.current = workspace?.id ?? null;
  }, [workspace?.id]);

  useEffect(() => {
    setTyped("");
    setError(null);
    setDeleting(false);
  }, [workspace?.id]);

  const close = () => {
    if (!deleting) onClose();
  };

  const normalizeTitle = (value: string) => value.replace(/\r\n?/g, "\n");

  const remove = async () => {
    const target = workspace;
    if (!target || normalizeTitle(typed) !== normalizeTitle(target.title)) return;
    const targetId = target.id;
    setDeleting(true);
    setError(null);
    try {
      await api.deleteSpace(targetId);
      if (workspaceIdRef.current !== targetId) return;
      onDeleted();
    } catch (caught) {
      if (workspaceIdRef.current !== targetId) return;
      setError(caught);
    } finally {
      if (workspaceIdRef.current === targetId) setDeleting(false);
    }
  };

  const confirm = (event: React.FormEvent) => {
    event.preventDefault();
    void remove();
  };

  return (
    <Dialog open={workspace !== null} onClose={close} title="Delete workspace">
      {workspace ? (
        <form className="dialog-form" onSubmit={confirm} aria-busy={deleting}>
          <p>
            Delete <strong data-ugc>{workspace.title}</strong>? Its sources, reports, runs and queued originals are
            removed permanently. Stored originals are cleared by the cleanup worker
          </p>
          <div className="field">
            <label htmlFor="workspace-delete-confirm">Type the workspace title to confirm</label>
            <textarea
              id="workspace-delete-confirm"
              rows={2}
              value={typed}
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => setTyped(event.target.value)}
            />
          </div>
          {error ? (
            <ErrorState error={error} title="Workspace could not be deleted" onRetry={() => void remove()} retryLabel="Retry delete" />
          ) : null}
          <div className="dialog-actions">
            <button type="button" className="btn btn-secondary" onClick={close} disabled={deleting}>
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn-danger"
              disabled={deleting || normalizeTitle(typed) !== normalizeTitle(workspace.title)}
            >
              <Icon name="trash" size={14} />
              {deleting ? "Deleting" : "Delete workspace"}
            </button>
          </div>
        </form>
      ) : null}
    </Dialog>
  );
}

export function SpacesPage() {
  const navigate = useNavigate();
  const { refreshSpaces, refreshMeta, spaces } = useAppContext();
  const [offset, setOffset] = useState(0);
  const [title, setTitle] = useState("");
  const [template, setTemplate] = useState<"career_intelligence" | "custom">("career_intelligence");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<unknown>(null);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Workspace | null>(null);
  const titleRef = useRef<HTMLInputElement>(null);

  const resource = useResource<WorkspaceList>(
    (signal) => api.listSpaces(PAGE_SIZE, offset, signal),
    [offset],
  );

  useEffect(() => {
    setFieldError(null);
  }, [title]);

  const onSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) {
      setFieldError("Enter a workspace title");
      titleRef.current?.focus();
      return;
    }
    if (trimmed.length > 200) {
      setFieldError("Title must be 200 characters or fewer");
      titleRef.current?.focus();
      return;
    }
    setSubmitting(true);
    setFormError(null);
    try {
      const created = await api.createSpace({ title: trimmed, template });
      refreshSpaces();
      refreshMeta();
      navigate(`/spaces/${created.id}/materials`);
    } catch (error) {
      setFormError(error);
    } finally {
      setSubmitting(false);
    }
  };

  const items = resource.data
    ? [...resource.data.items].sort((a, b) => {
        const diff = new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
        if (diff !== 0) return diff;
        return b.id.localeCompare(a.id);
      })
    : [];
  const total = resource.data?.pagination.total ?? 0;
  const hasSpaces = (spaces.length > 0 || total > 0) && items.length > 0;

  return (
    <AppFrame
      centerTitle="Spaces"
      breadcrumb={<span className="crumb-current">Spaces</span>}
      onRefresh={resource.reload}
    >
      <div className="page-shell">
        <div className="page-column">
          <div className="page-head">
            <h1>Personal spaces</h1>
            <p className="page-lead">
              Each space keeps its own sources, reports and runs. Nothing leaves this machine unless you configure a live model
            </p>
          </div>

          <form className="create-panel" onSubmit={onSubmit} aria-label="Create a space">
            <div className="field">
              <label htmlFor="space-title">Workspace title</label>
              <input
                id="space-title"
                ref={titleRef}
                type="text"
                value={title}
                maxLength={200}
                placeholder="Job search"
                onChange={(event) => setTitle(event.target.value)}
                aria-invalid={fieldError ? true : undefined}
                aria-describedby={fieldError ? "space-title-error" : undefined}
              />
              {fieldError ? (
                <div className="field-error" id="space-title-error" role="alert">
                  {fieldError}
                </div>
              ) : null}
            </div>
            <div className="field field-inline">
              <label htmlFor="space-template">Template</label>
              <select
                id="space-template"
                value={template}
                onChange={(event) => setTemplate(event.target.value as "career_intelligence" | "custom")}
              >
                <option value="career_intelligence">Career Intelligence</option>
                <option value="custom">Custom</option>
              </select>
            </div>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              <Icon name="plus" size={15} />
              {submitting ? "Creating" : "Create a space"}
            </button>
            {formError ? (
              <div className="form-error" role="alert">
                <span>{describeError(formError).message}</span>
                {describeError(formError).retryable ? (
                  <span className="muted">Retry with the same title</span>
                ) : null}
              </div>
            ) : null}
          </form>

          <section className="section-block" aria-labelledby="spaces-list-heading">
            <div className="section-head">
              <h2 id="spaces-list-heading">Your spaces</h2>
              {resource.data ? (
                <span className="section-meta">
                  {total} {pluralize(total, "space")}
                </span>
              ) : null}
            </div>
            {resource.loading && !resource.data ? (
              <LoadingState label="Loading spaces" rows={3} />
            ) : resource.error ? (
              <ErrorState error={resource.error} onRetry={resource.reload} title="Spaces could not be loaded" />
            ) : !hasSpaces ? (
              <EmptyState
                icon="spaces"
                title="No personal spaces yet"
                message="Create a space to import vacancies and a resume, or open the read-only simulated corpus first"
                action={
                  <button type="button" className="btn btn-primary" onClick={() => titleRef.current?.focus()}>
                    <Icon name="plus" size={15} />
                    Create a space
                  </button>
                }
                secondary={
                  <Link className="btn btn-secondary" to="/demo">
                    Open demo corpus
                  </Link>
                }
              />
            ) : (
              <div className="space-list" role="list">
                {items.map((space) => (
                  <div className="space-row" role="listitem" key={space.id}>
                    <span className="space-glyph" aria-hidden="true">
                      <Icon name="folder" size={16} />
                    </span>
                    <div className="space-row-main">
                      <Link className="space-link" to={`/spaces/${space.id}/materials`}>
                        {space.title}
                      </Link>
                      <div className="space-meta">
                        {templateLabel(space.template)} · Created {formatLongDate(space.created_at)} · Updated{" "}
                        {formatLongDate(space.updated_at)}
                      </div>
                    </div>
                    <div className="space-actions">
                      <Link className="btn btn-ghost" to={`/spaces/${space.id}/materials`}>
                        Open
                      </Link>
                      <button
                        type="button"
                        className="btn btn-danger-ghost"
                        onClick={() => setDeleteTarget(space)}
                        aria-label={`Delete ${space.title}`}
                      >
                        <Icon name="trash" size={13} />
                        Delete
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {resource.data && total > PAGE_SIZE ? (
              <div className="pagination" role="navigation" aria-label="Space pages">
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                >
                  Previous
                </button>
                <span className="pagination-info">
                  {offset + 1}-{Math.min(offset + PAGE_SIZE, total)} of {total}
                </span>
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  disabled={offset + PAGE_SIZE >= total}
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                >
                  Next
                </button>
              </div>
            ) : null}
          </section>

          <section className="demo-entry" aria-labelledby="demo-entry-heading">
            <div>
              <h2 id="demo-entry-heading">Demo corpus</h2>
              <p className="muted">
                Read-only simulated corpus with 30 synthetic vacancies, profile materials and notes. No keys or costs are used
              </p>
            </div>
            <Link className="btn btn-secondary" to="/demo">
              <Icon name="demo" size={15} />
              Open demo corpus
            </Link>
          </section>
        </div>
      </div>
      <DeleteWorkspaceDialog
        workspace={deleteTarget}
        onClose={() => setDeleteTarget(null)}
        onDeleted={() => {
          const wasLastOnPage = items.length === 1 && offset > 0;
          setDeleteTarget(null);
          if (wasLastOnPage) setOffset(Math.max(0, offset - PAGE_SIZE));
          refreshSpaces();
          refreshMeta();
          resource.reload();
        }}
      />
    </AppFrame>
  );
}
