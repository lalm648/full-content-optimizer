import { Card } from "@/components/ui/card";
import { formatDate, formatNumber } from "@/lib/utils";

function valueNode(value: unknown) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") return formatNumber(value);
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}T/.test(value)) return formatDate(value);
  if (Array.isArray(value) || typeof value === "object") {
    return (
      <pre className="whitespace-pre-wrap break-words text-sm text-ink-muted">
        {JSON.stringify(value, null, 2)}
      </pre>
    );
  }
  return String(value);
}

export function KeyValueGrid({
  title,
  value,
}: {
  title?: string;
  value: Record<string, unknown>;
}) {
  return (
    <Card className="p-6">
      {title ? <h3 className="mb-5 text-lg font-semibold">{title}</h3> : null}
      <dl className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {Object.entries(value).map(([key, item]) => (
          <div key={key} className="rounded-2xl bg-surface px-4 py-3">
            <dt className="text-xs uppercase tracking-[0.24em] text-ink-faint">{key}</dt>
            <dd className="mt-2 text-sm">{valueNode(item)}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}
