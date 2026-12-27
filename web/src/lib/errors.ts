import { ApiError } from "../api/client";
import { errorLabel } from "./format";

export interface ErrorInfo {
  code: string;
  message: string;
  retryable: boolean;
  requestId: string;
}

export function describeError(error: unknown): ErrorInfo {
  if (error instanceof ApiError) {
    const mapped = errorLabel(error.code, error.message);
    const message = error.code === "network_error" ? mapped : mapped || error.message;
    return {
      code: error.code,
      message,
      retryable: error.retryable,
      requestId: error.requestId,
    };
  }
  if (error instanceof Error) {
    return { code: "unknown", message: error.message || "The request failed", retryable: true, requestId: "" };
  }
  return { code: "unknown", message: "The request failed", retryable: true, requestId: "" };
}

export function errorInfoFromCode(code: string | null | undefined, fallback?: string | null): ErrorInfo {
  const resolved = code ?? "unknown";
  return {
    code: resolved,
    message: errorLabel(code, fallback),
    retryable: false,
    requestId: "",
  };
}
