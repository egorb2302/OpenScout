import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Job } from "../api/types";
import { JOB_STAGE_LABELS, isTerminalJob } from "./format";
import { isAbortError } from "./hooks";
import { PollTimeoutError, pollUntil } from "./poll";

export interface JobTracker {
  job: Job | null;
  timedOut: boolean;
  error: unknown;
  track: (job: Job | null, onDone?: (job: Job) => void) => void;
  refresh: () => void;
  retry: () => Promise<void>;
  stageLabel: string;
}

export function useJobTracker(): JobTracker {
  const [job, setJob] = useState<Job | null>(null);
  const [timedOut, setTimedOut] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [tick, setTick] = useState(0);
  const controllerRef = useRef<AbortController | null>(null);
  const onDoneRef = useRef<((job: Job) => void) | null>(null);

  const track = useCallback((next: Job | null, onDone?: (job: Job) => void) => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    onDoneRef.current = onDone ?? null;
    setError(null);
    setTimedOut(false);
    setJob(next);
    if (next) setTick((value) => value + 1);
  }, []);

  useEffect(() => {
    if (!job) return;
    if (isTerminalJob(job)) return;
    const controller = new AbortController();
    controllerRef.current = controller;
    let active = true;
    const jobId = job.job_id;
    const run = async () => {
      try {
        const final = await pollUntil({
          fetch: (signal) => api.getJob(jobId, signal),
          isTerminal: (value) => isTerminalJob(value),
          signal: controller.signal,
          onUpdate: (value) => {
            if (active) setJob(value);
          },
          initialMs: 700,
          maxMs: 4000,
          timeoutMs: 180000,
        });
        if (active) setJob(final);
      } catch (caught) {
        if (!active || isAbortError(caught)) return;
        if (caught instanceof PollTimeoutError) setTimedOut(true);
        else setError(caught);
      }
    };
    void run();
    return () => {
      active = false;
      controller.abort();
    };
  }, [job?.job_id, tick]);

  useEffect(() => {
    if (!job || !isTerminalJob(job)) return;
    const callback = onDoneRef.current;
    if (callback) {
      onDoneRef.current = null;
      callback(job);
    }
  }, [job]);

  const refresh = useCallback(() => {
    setError(null);
    setTimedOut(false);
    setTick((value) => value + 1);
  }, []);

  const retry = useCallback(async () => {
    if (!job) return;
    const next = await api.retryJob(job.job_id);
    const callback = onDoneRef.current;
    controllerRef.current?.abort();
    setError(null);
    setTimedOut(false);
    setJob(next);
    onDoneRef.current = callback;
    setTick((value) => value + 1);
  }, [job]);

  return {
    job,
    timedOut,
    error,
    track,
    refresh,
    retry,
    stageLabel: job ? (JOB_STAGE_LABELS[job.stage] ?? job.stage) : "Queued",
  };
}
