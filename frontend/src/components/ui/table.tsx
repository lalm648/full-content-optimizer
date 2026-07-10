import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { formatBytes, formatDate, formatNumber } from "@/lib/utils";

export type Column<T> = {
  key: keyof T | string;
  label: string;
  type?: "text" | "date" | "number" | "bytes" | "status" | "json";
  render?: (row: T) => React.ReactNode;
};

function renderValue(type: Column<any>["type"], value: unknown) {
  if (value === null || value === undefined || value === "") return "—";
  if (type === "date" && typeof value === "string") return formatDate(value);
  if (type === "number" && typeof value === "number") return formatNumber(value);
  if (type === "bytes" && typeof value === "number") return formatBytes(value);
  if (type === "status" && typeof value === "string") return <Badge>{value}</Badge>;
  if (type === "json") {
    return (
      <pre className="max-w-[28rem] whitespace-pre-wrap break-words text-xs text-ink-muted">
        {JSON.stringify(value, null, 2)}
      </pre>
    );
  }
  if (Array.isArray(value)) return value.length ? value.join(", ") : "—";
  if (typeof value === "object") {
    return (
      <pre className="max-w-[28rem] whitespace-pre-wrap break-words text-xs text-ink-muted">
        {JSON.stringify(value, null, 2)}
      </pre>
    );
  }
  return String(value);
}

export function DataTable<T extends Record<string, unknown>>({
  title,
  subtitle,
  columns,
  rows,
}: {
  title?: string;
  subtitle?: string;
  columns: Column<T>[];
  rows?: T[] | null;
}) {
  const safeRows = Array.isArray(rows) ? rows : [];

  return (
    <Card className="overflow-hidden">
      {title ? (
        <div className="border-b border-edge/70 px-6 py-5">
          <h3 className="text-lg font-semibold">{title}</h3>
          {subtitle ? <p className="mt-1 text-sm text-ink-muted">{subtitle}</p> : null}
        </div>
      ) : null}

      <div className="overflow-x-auto">
        <table className="min-w-full border-collapse text-left text-sm">
          <thead className="bg-surface">
            <tr>
              {columns.map((column) => (
                <th key={column.label} className="px-6 py-3 font-medium text-ink-muted">
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {safeRows.length ? (
              safeRows.map((row, index) => (
                <tr key={(row.id as string | undefined) ?? index} className="border-t border-edge/60">
                  {columns.map((column) => {
                    const value = row[column.key as keyof T];
                    return (
                      <td key={column.label} className="px-6 py-4 align-top">
                        {column.render ? column.render(row) : renderValue(column.type, value)}
                      </td>
                    );
                  })}
                </tr>
              ))
            ) : (
              <tr className="border-t border-edge/60">
                <td
                  className="px-6 py-8 text-sm text-ink-muted"
                  colSpan={Math.max(columns.length, 1)}
                >
                  No rows to display.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
