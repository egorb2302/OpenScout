import type { ReactNode } from "react";
import { Icon, SourceMark, type IconName } from "./Icon";
import { markSpec } from "../lib/marks";
import { describeError } from "../lib/errors";

export function Keycap({ children }: { children: ReactNode }) {
  return <kbd className="keycap">{children}</kbd>;
}

export function SourceGlyph({ label, size = 26 }: { label: string; size?: number }) {
  const spec = markSpec(label);
  return <SourceMark variant={spec.variant} color={spec.color} size={size} />;
}

export function LoadingState({
  label,
  rows = 4,
  compact = false,
}: {
  label: string;
  rows?: number;
  compact?: boolean;
}) {
  return (
    <div className={compact ? "state-block state-compact" : "state-block"} role="status" aria-live="polite" aria-busy="true">
      <span className="sr-only">{label}</span>
      <div className="skeleton-list" aria-hidden="true">
        {Array.from({ length: rows }).map((_, index) => (
          <div className="skeleton-row" key={index}>
            <span className="skeleton-mark" />
            <span className="skeleton-lines">
              <span className="skeleton-line skeleton-line-wide" />
              <span className="skeleton-line skeleton-line-short" />
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function ErrorState({
  error,
  onRetry,
  title = "Something went wrong",
  retryLabel = "Retry",
}: {
  error: unknown;
  onRetry?: () => void;
  title?: string;
  retryLabel?: string;
}) {
  const info = describeError(error);
  return (
    <div className="state-block state-error" role="alert">
      <span className="state-icon" aria-hidden="true">
        <Icon name="alert" size={18} />
      </span>
      <div className="state-copy">
        <h2>{title}</h2>
        <p>{info.message}</p>
        {info.requestId ? <p className="state-meta">Request {info.requestId}</p> : null}
      </div>
      {onRetry ? (
        <button type="button" className="btn btn-secondary" onClick={onRetry}>
          <Icon name="refresh" size={14} />
          {retryLabel}
        </button>
      ) : null}
    </div>
  );
}

export function EmptyState({
  title,
  message,
  action,
  secondary,
  icon = "search",
}: {
  title: string;
  message: string;
  action?: ReactNode;
  secondary?: ReactNode;
  icon?: IconName;
}) {
  return (
    <div className="state-block state-empty">
      <span className="state-icon" aria-hidden="true">
        <Icon name={icon} size={18} />
      </span>
      <div className="state-copy">
        <h2>{title}</h2>
        <p>{message}</p>
      </div>
      {action || secondary ? (
        <div className="state-actions">
          {action}
          {secondary}
        </div>
      ) : null}
    </div>
  );
}

export function Badge({
  children,
  tone = "neutral",
  title,
}: {
  children: ReactNode;
  tone?: "neutral" | "info" | "caution" | "danger" | "success";
  title?: string;
}) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}
