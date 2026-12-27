import { useCallback, useEffect, useState } from "react";

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

export interface ResourceState<T> {
  data: T | null;
  loading: boolean;
  error: unknown;
}

export function useResource<T>(
  loader: (signal: AbortSignal) => Promise<T>,
  deps: ReadonlyArray<unknown>,
): ResourceState<T> & { reload: () => void; setData: (value: T | null) => void } {
  const [state, setState] = useState<ResourceState<T>>({ data: null, loading: true, error: null });
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setState((previous) => ({ data: previous.data, loading: true, error: null }));
    loader(controller.signal)
      .then((data) => {
        if (!active) return;
        setState({ data, loading: false, error: null });
      })
      .catch((error: unknown) => {
        if (!active || isAbortError(error)) return;
        setState((previous) => ({ data: previous.data, loading: false, error }));
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [...deps, version]);

  const reload = useCallback(() => setVersion((value) => value + 1), []);
  const setData = useCallback((value: T | null) => {
    setState({ data: value, loading: false, error: null });
  }, []);
  return { ...state, reload, setData };
}
