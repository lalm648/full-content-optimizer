import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat().format(value);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

export function titleCase(value: string): string {
  return value.replace(/[_-]/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Map any backend status string to a badge tone. */
export function statusTone(
  status: string | null | undefined,
): "green" | "amber" | "red" | "blue" | "gray" | "violet" {
  if (!status) return "gray";
  const s = status.toLowerCase();
  if (/(completed|approved|synced|connected|updated_in_shopify|ready$|success|active|passed|ok)/.test(s))
    return "green";
  if (/(failed|error|dead_letter|blocked|critical|rejected|disconnected|unavailable)/.test(s)) return "red";
  if (/(pending|queued|running|generating|syncing|processing|needs_review|needs_content|paused|validating|ready_with_warnings|partial|high)/.test(s))
    return "amber";
  if (/(draft|generated|imported|scanned|proposed|medium)/.test(s)) return "blue";
  if (/(regeneration|low|archived)/.test(s)) return "violet";
  return "gray";
}

export function scoreTone(score: number | null | undefined): "green" | "amber" | "red" | "gray" {
  if (score === null || score === undefined) return "gray";
  if (score >= 80) return "green";
  if (score >= 50) return "amber";
  return "red";
}
