import { describe, expect, it } from "vitest";
import { ApiError, parseErrorResponse } from "../api/client";
import { IdempotencyKeeper, LatestGate } from "./latest";
import { stableStringify, parseResearchFilters, researchFiltersToSearch, buildResearchBody, buildSearchBody } from "./filters";
import {
  costView,
  formatCostValue,
  errorLabel,
  formatIsoDate,
  formatLatency,
  formatShare,
  pluralize,
  priorityLabel,
  sourceState,
  titleParts,
  classificationLabel,
  verificationLabel,
  outcomeLabel,
  runCallCostLabel,
  runCostSummary,
  runStatusLabel,
  sampleSummary,
} from "./format";
import { nextDelay, pollUntil, PollTimeoutError } from "./poll";
import type { Job, QuestionRun, Source, Usage } from "../api/types";

function usage(overrides: Partial<Usage> = {}): Usage {
  return {
    provider: "reference",
    model_id: "demo-extractive-v1",
    prompt_revision: "p1",
    schema_revision: "s1",
    latency_ms: 12.5,
    input_tokens: 10,
    output_tokens: 5,
    cost_estimate: 0,
    outcome: "ok",
    ...overrides,
  };
}

function source(overrides: Partial<Source> = {}): Source {
  return {
    id: "s1",
    workspace_id: "w1",
    kind: "vacancy",
    title: "RAG Engineer - Vector Grove Labs",
    source_uri: null,
    slug: null,
    excluded: false,
    archived_at: null,
    deleted_at: null,
    current_version_id: null,
    current_version: null,
    latest_job: null,
    created_at: "2026-11-05T00:00:00Z",
    updated_at: "2026-11-05T00:00:00Z",
    ...overrides,
  };
}

function job(overrides: Partial<Job> = {}): Job {
  return {
    job_id: "j1",
    source_id: "s1",
    operation: "import",
    stage: "queued",
    error_code: null,
    reason: null,
    retryable: false,
    attempt: 0,
    max_attempts: 3,
    page_count: null,
    result_version_id: null,
    lease_until: null,
    created_at: "2026-11-05T00:00:00Z",
    updated_at: "2026-11-05T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

function run(overrides: Partial<QuestionRun> = {}): QuestionRun {
  return {
    run_id: "r1",
    workspace_id: "w1",
    status: "queued",
    outcome: null,
    evidence_lost: false,
    error_code: null,
    reason: null,
    retryable: false,
    attempt: 0,
    max_attempts: 3,
    provider: "reference",
    simulated: true,
    model_id: "demo-extractive-v1",
    question: "q",
    filters: {},
    top_k: 5,
    strategy: "hybrid",
    reranker: "none",
    retrieval_config: {},
    corpus_revision: "s01-v1",
    candidate_ids: [],
    coverage: {
      matched_sources: 0,
      allowed_sources: 0,
      searchable_sources: 0,
      candidate_count: 0,
      selected_passages: 0,
      context_tokens: 0,
      skipped: {},
      corpus_revision: "s01-v1",
    },
    usage: null,
    claims: [],
    citations: [],
    missing_evidence: [],
    error_details: [],
    model_call_count: 0,
    validation_attempts: 0,
    calls: [],
    verification: {
      status: "not_available",
      citations_live: 0,
      citations_lost: 0,
      semantic_entailment: "not_evaluated",
    },
    created_at: "2026-11-05T00:00:00Z",
    updated_at: "2026-11-05T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

describe("api error mapping", () => {
  it("maps an error envelope and keeps request_id, retryable and details", async () => {
    const response = new Response(
      JSON.stringify({
        code: "idempotency_conflict",
        message: "Idempotency-Key was reused with a different request body",
        retryable: false,
        request_id: "abc123",
        details: [{ loc: "body.title", type: "string_too_long", msg: "Input is too long" }],
      }),
      { status: 409, headers: { "content-type": "application/json" } },
    );
    const error = await parseErrorResponse(response);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("idempotency_conflict");
    expect(error.retryable).toBe(false);
    expect(error.requestId).toBe("abc123");
    expect(error.status).toBe(409);
    expect(error.details).toHaveLength(1);
  });

  it("maps a non-json failure body to network_error and stays retryable", async () => {
    const response = new Response("<html>upstream failure</html>", { status: 502 });
    const error = await parseErrorResponse(response);
    expect(error.code).toBe("network_error");
    expect(error.retryable).toBe(true);
    expect(error.message).not.toContain("<html>");
  });

  it("maps an unexpected json object to network_error", async () => {
    const response = new Response(JSON.stringify({ ok: true }), { status: 500 });
    const error = await parseErrorResponse(response);
    expect(error.code).toBe("network_error");
    expect(error.retryable).toBe(true);
  });
});

describe("idempotency and latest gates", () => {
  it("keeps the same key for the same body and resets when the body changes", () => {
    let calls = 0;
    const keeper = new IdempotencyKeeper(() => `key-${++calls}`);
    const first = keeper.keyFor(stableStringify({ body: "A" }));
    expect(keeper.keyFor(stableStringify({ body: "A" }))).toBe(first);
    const second = keeper.keyFor(stableStringify({ body: "B" }));
    expect(second).not.toBe(first);
    keeper.reset();
    expect(keeper.keyFor(stableStringify({ body: "B" }))).toBe("key-3");
  });

  it("rejects a late A result after B starts", () => {
    const gate = new LatestGate();
    const tokenA = gate.start();
    const tokenB = gate.start();
    expect(gate.isCurrent(tokenA)).toBe(false);
    expect(gate.isCurrent(tokenB)).toBe(true);
    gate.cancel();
    expect(gate.isCurrent(tokenB)).toBe(false);
  });
});

describe("filter serialization", () => {
  it("parses and serializes safe filter fields only", () => {
    const search = new URLSearchParams("kind=vacancy,note,bad&strategy=lexical&reranker=local-coverage-v1&top_k=3&question=secret");
    const filters = parseResearchFilters(search);
    expect(filters).toEqual({
      kinds: ["vacancy", "note"],
      strategy: "lexical",
      reranker: "local-coverage-v1",
      top_k: 3,
    });
    const serialized = researchFiltersToSearch(filters);
    expect(serialized.get("kind")).toBe("vacancy,note");
    expect(serialized.get("strategy")).toBe("lexical");
    expect(serialized.get("reranker")).toBe("local-coverage-v1");
    expect(serialized.get("top_k")).toBe("3");
    expect(serialized.toString()).not.toContain("question");
  });

  it("falls back on invalid filter values and omits defaults", () => {
    const filters = parseResearchFilters(new URLSearchParams("strategy=other&top_k=99&reranker=x"));
    expect(filters).toEqual({ kinds: [], strategy: "hybrid", reranker: "none", top_k: 5 });
    expect(researchFiltersToSearch(filters).toString()).toBe("");
  });

  it("builds question and search bodies with the same query and filters", () => {
    const filters = { kinds: ["vacancy"] as const, strategy: "hybrid" as const, reranker: "none" as const, top_k: 4 };
    const questionBody = buildResearchBody("Where is RAG?", { ...filters, kinds: ["vacancy"] }, ["s1"]);
    const searchBody = buildSearchBody("Where is RAG?", { ...filters, kinds: ["vacancy"] }, ["s1"], 7);
    expect(questionBody).toEqual({
      question: "Where is RAG?",
      kinds: ["vacancy"],
      source_ids: ["s1"],
      top_k: 4,
      strategy: "hybrid",
      reranker: "none",
    });
    expect(searchBody).toEqual({
      query: "Where is RAG?",
      kinds: ["vacancy"],
      source_ids: ["s1"],
      limit: 7,
      strategy: "hybrid",
      reranker: "none",
    });
  });
});

describe("format helpers", () => {
  it("formats null cost as a dash with tariff text and zero cost as simulated zero", () => {
    expect(costView(usage({ cost_estimate: null }))).toEqual({
      text: "—",
      note: "Tariff not configured",
      simulatedZero: false,
      known: false,
    });
    expect(costView(usage({ cost_estimate: 0 }))).toEqual({
      text: "$0.00",
      note: "Simulated reference model",
      simulatedZero: true,
      known: true,
    });
    expect(costView(null)).toEqual({
      text: "—",
      note: "Not available yet",
      simulatedZero: false,
      known: false,
    });
    expect(costView(usage({ cost_estimate: 0.0012, provider: "live" })).text).toBe("$0.0012");
  });

  it("formats dates, latency, shares, counts and labels", () => {
    expect(formatIsoDate("2026-11-05T23:30:00Z")).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(formatLatency(null)).toBe("—");
    expect(formatLatency(950)).toBe("950 ms");
    expect(formatLatency(1240)).toBe("1.24 s");
    expect(formatShare(null)).toBe("—");
    expect(formatShare(0.666666)).toBe("66.7%");
    expect(formatShare(0.67)).toBe("67%");
    expect(pluralize(1, "source")).toBe("source");
    expect(pluralize(2, "source")).toBe("sources");
    expect(pluralize(0, "vacancy", "vacancies")).toBe("vacancies");
    expect(priorityLabel("preferred")).toBe("Preferred");
    expect(priorityLabel(null)).toBe("Not set");
    expect(errorLabel("needs_ocr")).toContain("needs recognition");
    expect(errorLabel("unknown_code", "A reason")).toBe("A reason");
    expect(errorLabel("unknown_code")).toBe("The request failed");
  });

  it("maps profile classification, verification, outcome and status labels", () => {
    expect(classificationLabel("learning_only")).toBe("Course only");
    expect(classificationLabel("resume_experience")).toBe("Resume experience");
    expect(classificationLabel("project_practice")).toBe("Project practice");
    expect(verificationLabel("verified")).toBe("Citations verified");
    expect(verificationLabel("lost")).toBe("Evidence lost");
    expect(outcomeLabel("answered")).toBe("Answered");
    expect(outcomeLabel(null)).toBe("—");
    expect(runStatusLabel("answering")).toBe("Answering");
  });

  it("splits source titles without leaving separator dashes in the UI", () => {
    expect(titleParts("RAG Engineer — Vector Grove Labs")).toEqual({
      primary: "RAG Engineer",
      secondary: "Vector Grove Labs",
    });
    expect(
      titleParts("RAG Engineer — Vector Grove Labs", { role: "RAG Engineer", employer: "Vector Grove Labs" }),
    ).toEqual({ primary: "RAG Engineer", secondary: "Vector Grove Labs" });
    expect(titleParts("Resume - Synthetic Candidate")).toEqual({
      primary: "Resume",
      secondary: "Synthetic Candidate",
    });
    expect(titleParts("Plain title")).toEqual({ primary: "Plain title", secondary: null });
  });

  it("maps source job status honestly", () => {
    expect(sourceState(source()).key).toBe("queued");
    expect(sourceState(source({ latest_job: job({ stage: "parsing" }) })).key).toBe("parsing");
    const failed = sourceState(
      source({ latest_job: job({ stage: "failed", error_code: "needs_ocr", retryable: false, reason: null }) }),
    );
    expect(failed.key).toBe("failed");
    expect(failed.detail).toContain("needs recognition");
    expect(failed.retryable).toBe(false);
    const ready = sourceState(source({ latest_job: job({ stage: "ready" }) }));
    expect(ready.key).toBe("ready");
    const deleted = sourceState(source({ deleted_at: "2026-11-06T00:00:00Z" }));
    expect(deleted.key).toBe("deleted");
  });

  it("builds the six sample counters for a report", () => {
    const rows = sampleSummary({
      matched_sources: 10,
      matched_unique_documents: 10,
      duplicates_removed: 0,
      valid_unique_vacancies: 10,
      unrecognized_unique_documents: 0,
      lost_unique_vacancies: 0,
      snapshot_valid_unique_vacancies: 10,
      snapshot_unrecognized_unique_documents: 0,
    });
    expect(rows.map((row) => row.label)).toEqual([
      "Matched sources",
      "Unique documents",
      "Duplicates removed",
      "Live N",
      "Unrecognized",
      "Lost",
    ]);
  });
});

describe("polling", () => {
  it("grows delay exponentially up to the cap", () => {
    expect(nextDelay(700)).toBe(1120);
    expect(nextDelay(4000)).toBe(4000);
  });

  it("polls until terminal and calls onUpdate", async () => {
    const values = [run({ status: "queued" }), run({ status: "answering" }), run({ status: "ready" })];
    let index = 0;
    const updates: string[] = [];
    const final = await pollUntil({
      fetch: async () => values[Math.min(index++, values.length - 1)],
      isTerminal: (value) => value.status === "ready" || value.status === "failed",
      signal: new AbortController().signal,
      onUpdate: (value) => updates.push(value.status),
      sleep: async () => undefined,
    });
    expect(final.status).toBe("ready");
    expect(updates).toEqual(["queued", "answering", "ready"]);
  });

  it("stops at the three minute cap with a timeout signal", async () => {
    const controller = new AbortController();
    await expect(
      pollUntil({
        fetch: async () => run({ status: "answering" }),
        isTerminal: (value) => value.status === "ready" || value.status === "failed",
        signal: controller.signal,
        timeoutMs: 0,
        sleep: async () => undefined,
      }),
    ).rejects.toBeInstanceOf(PollTimeoutError);
  });

  it("aborts on the signal", async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(
      pollUntil({
        fetch: async () => run(),
        isTerminal: () => false,
        signal: controller.signal,
        sleep: async () => undefined,
      }),
    ).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("run cost summary", () => {
  it("distinguishes pending runs, ended runs without usage and missing tariffs", () => {
    expect(
      runCostSummary([{ usage: null, simulated: true, provider: "reference", status: "queued" }]),
    ).toEqual({
      text: "—",
      note: "Not available yet",
    });
    expect(
      runCostSummary([{ usage: null, simulated: true, provider: "reference", status: "failed" }]),
    ).toEqual({
      text: "—",
      note: "1 run ended without recorded usage",
    });
    expect(
      runCostSummary([
        { usage: usage({ cost_estimate: null }), simulated: false, provider: "live", status: "ready" },
      ]),
    ).toEqual({
      text: "—",
      note: "Tariff not configured",
    });
    expect(
      runCostSummary([
        {
          usage: usage({ cost_estimate: null, input_tokens: null, output_tokens: null, outcome: "model_cost_unknown" }),
          simulated: false,
          provider: "live",
          status: "failed",
        },
      ]),
    ).toEqual({
      text: "—",
      note: "Provider usage not reported",
    });
    expect(
      runCostSummary([
        {
          usage: usage({ cost_estimate: null, input_tokens: null, output_tokens: null, outcome: "ok" }),
          simulated: false,
          provider: "live",
          status: "ready",
        },
      ]),
    ).toEqual({
      text: "—",
      note: "Provider usage not reported",
    });
    expect(
      runCostSummary([
        {
          usage: usage({ cost_estimate: null, outcome: "model_cost_limit_unverifiable" }),
          simulated: false,
          provider: "live",
          status: "failed",
        },
      ]),
    ).toEqual({
      text: "—",
      note: "Tariff not configured",
    });
    expect(
      runCostSummary([
        { usage: null, simulated: true, provider: "reference", status: "queued" },
        { usage: usage({ cost_estimate: null }), simulated: false, provider: "live", status: "ready" },
      ]),
    ).toEqual({
      text: "—",
      note: "1 run awaiting usage · 1 run with tariff not configured",
    });
  });

  it("labels simulated zero cost, real configured cost and small amounts", () => {
    expect(
      runCostSummary([
        { usage: usage({ cost_estimate: 0 }), simulated: true, provider: "reference", status: "ready" },
      ]),
    ).toEqual({
      text: "$0.00",
      note: "Simulated reference model · 1 run at $0.00",
    });
    expect(
      runCostSummary([
        { usage: usage({ cost_estimate: 0.0123 }), simulated: false, provider: "live", status: "ready" },
      ]),
    ).toEqual({
      text: "$0.0123",
      note: "All runs on this page have a configured tariff",
    });
    expect(
      runCostSummary([
        { usage: usage({ cost_estimate: 0.000024 }), simulated: false, provider: "live", status: "ready" },
      ]),
    ).toEqual({
      text: "<$0.0001",
      note: "All runs on this page have a configured tariff",
    });
    expect(formatCostValue(0)).toBe("$0.00");
    expect(formatCostValue(0.000024)).toBe("<$0.0001");
    expect(formatCostValue(0.0123)).toBe("$0.0123");
    expect(formatCostValue(null)).toBe("—");
    expect(
      costView(usage({ cost_estimate: null, input_tokens: null, output_tokens: null, outcome: "model_cost_unknown" })).note,
    ).toBe("Provider usage not reported");
    expect(costView(usage({ cost_estimate: null, input_tokens: null, output_tokens: null, outcome: "not_dispatched" }))).toEqual(
      {
        text: "—",
        note: "Not dispatched",
        simulatedZero: false,
        known: false,
      },
    );
    expect(costView(null, "failed").note).toBe("Ended without recorded usage");
    expect(costView(null, "queued").note).toBe("Not available yet");
  });

  it("labels runs cancelled before dispatch separately from missing usage", () => {
    const notDispatched = usage({
      cost_estimate: null,
      input_tokens: null,
      output_tokens: null,
      outcome: "not_dispatched",
    });
    expect(runCostSummary([{ usage: notDispatched, simulated: false, provider: "live", status: "failed" }])).toEqual({
      text: "—",
      note: "Not dispatched",
    });
    expect(
      runCostSummary([
        { usage: notDispatched, simulated: false, provider: "live", status: "failed" },
        {
          usage: usage({ cost_estimate: null, input_tokens: null, output_tokens: null, outcome: "model_cost_unknown" }),
          simulated: false,
          provider: "live",
          status: "failed",
        },
      ]),
    ).toEqual({
      text: "—",
      note: "1 run not dispatched · 1 run without provider usage",
    });
    expect(
      runCostSummary([
        { usage: usage({ cost_estimate: 0.0123 }), simulated: false, provider: "live", status: "ready" },
        { usage: notDispatched, simulated: false, provider: "live", status: "failed" },
      ]),
    ).toEqual({
      text: "$0.0123",
      note: "1 run not dispatched",
    });
  });

  it("labels reserved calls before checking empty token usage", () => {
    const reservedCall = {
      status: "reserved",
      outcome: null,
      input_tokens: null,
      output_tokens: null,
      cost_estimate: null,
      reserved_cost_usd: 0.0123,
    };
    expect(runCallCostLabel(reservedCall)).toBe("reserved $0.0123");
    expect(runCallCostLabel({ ...reservedCall, reserved_cost_usd: null })).toBe("Awaiting usage");
    expect(runCallCostLabel({ ...reservedCall, status: "completed", outcome: "model_cost_unknown" })).toBe(
      "Provider usage not reported",
    );
    expect(
      runCallCostLabel({
        ...reservedCall,
        status: "completed",
        outcome: "ok",
        input_tokens: 10,
        output_tokens: 5,
        reserved_cost_usd: null,
      }),
    ).toBe("Tariff not configured");
    expect(
      runCallCostLabel({
        ...reservedCall,
        status: "completed",
        outcome: "ok",
        cost_estimate: 0.000024,
        reserved_cost_usd: null,
      }),
    ).toBe("<$0.0001");
  });

  it("labels calls cancelled before dispatch without claiming provider usage", () => {
    expect(
      runCallCostLabel({
        status: "cancelled",
        outcome: "not_dispatched",
        input_tokens: null,
        output_tokens: null,
        cost_estimate: null,
        reserved_cost_usd: 0.0123,
      }),
    ).toBe("Not dispatched");
  });
});
