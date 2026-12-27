export interface MarkSpec {
  variant: number;
  color: string;
}

const MARK_COLORS = [
  "#7ccf8a",
  "#7fb7ff",
  "#b79cff",
  "#f28b82",
  "#e7c15a",
  "#6fd3c7",
  "#f2a65a",
  "#9dd66f",
];

export function markSpec(label: string): MarkSpec {
  let hash = 2166136261;
  for (let index = 0; index < label.length; index += 1) {
    hash ^= label.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  const normalized = hash >>> 0;
  return {
    variant: normalized % 8,
    color: MARK_COLORS[(normalized >>> 3) % MARK_COLORS.length],
  };
}
