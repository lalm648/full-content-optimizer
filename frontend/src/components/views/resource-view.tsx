"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { KeyValueGrid } from "@/components/ui/key-value-grid";
import { DataTable } from "@/components/ui/table";
import type { AppRoute } from "@/lib/routes";

function normalize(data: unknown) {
  if (Array.isArray(data)) {
    return { mode: "array" as const, rows: data as Record<string, unknown>[] };
  }

  if (data && typeof data === "object" && Array.isArray((data as any).items)) {
    const objectData = data as Record<string, unknown>;
    return {
      mode: "paged" as const,
      rows: objectData.items as Record<string, unknown>[],
      meta: Object.fromEntries(
        Object.entries(objectData).filter(([key]) => key !== "items"),
      ),
    };
  }

  if (typeof data === "string") {
    const trimmed = data.trim();
    return {
      mode: "text" as const,
      value: trimmed,
      looksLikeHtml: /^<!doctype html|^<html/i.test(trimmed),
    };
  }

  return { mode: "object" as const, value: (data ?? {}) as Record<string, unknown> };
}

export function ResourceView({ route }: { route: AppRoute }) {
  const query = useQuery({
    queryKey: [route.href, route.endpoint],
    queryFn: () => api.get<unknown>(route.endpoint),
  });

  const normalized = normalize(query.data);

  return (
    <div className="space-y-6">
      <Card className="p-6">
        <p className="text-xs uppercase tracking-[0.3em] text-ink-faint">{route.eyebrow}</p>
        <h1 className="mt-2 text-3xl font-semibold">{route.title}</h1>
        <p className="mt-3 max-w-3xl text-sm text-ink-muted">{route.description}</p>
      </Card>

      {query.isLoading ? (
        <Card className="p-6 text-sm text-ink-muted">Loading data from {route.endpoint}...</Card>
      ) : null}

      {query.isError ? (
        <Card className="p-6 text-sm text-red-700">
          {(query.error as Error).message}
        </Card>
      ) : null}

      {!query.isLoading && !query.isError && normalized.mode === "text" ? (
        <Card className="p-6 text-sm text-red-700">
          {normalized.looksLikeHtml
            ? "The frontend received an HTML page instead of JSON from the API. This usually means /api is hitting the Next.js server instead of the FastAPI backend."
            : normalized.value || "The API returned plain text instead of structured JSON."}
        </Card>
      ) : null}

      {!query.isLoading && !query.isError && normalized.mode === "object" ? (
        <KeyValueGrid title="Live response" value={normalized.value} />
      ) : null}

      {!query.isLoading &&
      !query.isError &&
      (normalized.mode === "array" || normalized.mode === "paged") ? (
        <DataTable
          title={route.tableTitle}
          subtitle={
            normalized.mode === "paged"
              ? `Page metadata: ${JSON.stringify(normalized.meta)}`
              : route.description
          }
          columns={route.columns}
          rows={normalized.rows}
        />
      ) : null}
    </div>
  );
}
