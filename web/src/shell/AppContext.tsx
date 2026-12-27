import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Meta, Workspace } from "../api/types";

interface AppContextValue {
  meta: Meta | null;
  metaError: unknown;
  metaLoading: boolean;
  spaces: Workspace[];
  spacesError: unknown;
  spacesLoading: boolean;
  refreshMeta: () => void;
  refreshSpaces: () => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export function AppProvider({ children }: { children: ReactNode }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [metaError, setMetaError] = useState<unknown>(null);
  const [metaLoading, setMetaLoading] = useState(true);
  const [spaces, setSpaces] = useState<Workspace[]>([]);
  const [spacesError, setSpacesError] = useState<unknown>(null);
  const [spacesLoading, setSpacesLoading] = useState(true);
  const [metaVersion, setMetaVersion] = useState(0);
  const [spacesVersion, setSpacesVersion] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setMetaLoading(true);
    api
      .meta(controller.signal)
      .then((data) => {
        if (!active) return;
        setMeta(data);
        setMetaError(null);
        setMetaLoading(false);
      })
      .catch((error: unknown) => {
        if (!active || (error instanceof DOMException && error.name === "AbortError")) return;
        setMetaError(error);
        setMetaLoading(false);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [metaVersion]);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setSpacesLoading(true);
    api
      .listSpaces(50, 0, controller.signal)
      .then((data) => {
        if (!active) return;
        setSpaces(data.items);
        setSpacesError(null);
        setSpacesLoading(false);
      })
      .catch((error: unknown) => {
        if (!active || (error instanceof DOMException && error.name === "AbortError")) return;
        setSpacesError(error);
        setSpacesLoading(false);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [spacesVersion]);

  const refreshMeta = useCallback(() => setMetaVersion((value) => value + 1), []);
  const refreshSpaces = useCallback(() => setSpacesVersion((value) => value + 1), []);

  return (
    <AppContext.Provider
      value={{
        meta,
        metaError,
        metaLoading,
        spaces,
        spacesError,
        spacesLoading,
        refreshMeta,
        refreshSpaces,
      }}
    >
      {children}
    </AppContext.Provider>
  );
}

export function useAppContext(): AppContextValue {
  const value = useContext(AppContext);
  if (!value) throw new Error("App context is not available");
  return value;
}
