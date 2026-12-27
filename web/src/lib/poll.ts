export interface PollOptions<T> {
  fetch: (signal: AbortSignal) => Promise<T>;
  isTerminal: (value: T) => boolean;
  signal: AbortSignal;
  onUpdate?: (value: T) => void;
  initialMs?: number;
  maxMs?: number;
  timeoutMs?: number;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
}

export class PollTimeoutError extends Error {
  constructor() {
    super("still_processing");
    this.name = "PollTimeoutError";
  }
}

export function nextDelay(current: number, maxMs = 4000): number {
  return Math.min(maxMs, Math.round(current * 1.6));
}

export function defaultSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    let timer = 0;
    const cleanup = () => {
      window.clearTimeout(timer);
      signal.removeEventListener("abort", onAbort);
    };
    const onAbort = () => {
      cleanup();
      reject(new DOMException("Aborted", "AbortError"));
    };
    const run = () => {
      if (typeof document !== "undefined" && document.hidden) {
        document.addEventListener("visibilitychange", onVisible, { once: true });
        signal.addEventListener("abort", onAbort, { once: true });
        return;
      }
      timer = window.setTimeout(() => {
        cleanup();
        document.removeEventListener("visibilitychange", onVisible);
        resolve();
      }, ms);
    };
    const onVisible = () => {
      if (!document.hidden) {
        document.removeEventListener("visibilitychange", onVisible);
        signal.removeEventListener("abort", onAbort);
        run();
      }
    };
    signal.addEventListener("abort", onAbort, { once: true });
    run();
  });
}

export async function pollUntil<T>(options: PollOptions<T>): Promise<T> {
  const initialMs = options.initialMs ?? 700;
  const maxMs = options.maxMs ?? 4000;
  const timeoutMs = options.timeoutMs ?? 180000;
  const sleep = options.sleep ?? defaultSleep;
  const started = Date.now();
  let delay = initialMs;
  let first = true;
  for (;;) {
    if (options.signal.aborted) throw new DOMException("Aborted", "AbortError");
    const value = await options.fetch(options.signal);
    options.onUpdate?.(value);
    if (options.isTerminal(value)) return value;
    if (Date.now() - started >= timeoutMs) throw new PollTimeoutError();
    if (!first) delay = nextDelay(delay, maxMs);
    first = false;
    await sleep(delay, options.signal);
  }
}
