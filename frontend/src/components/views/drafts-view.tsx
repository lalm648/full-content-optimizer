"use client";

/**
 * Fast-paced draft review — step 3 of the pipeline.
 *
 * Side-by-side original vs. generated for every draft, filterable by field
 * and by generation job (arrives pre-filtered from a finished "Fix in bulk"
 * run). Approve/reject per row, or select everything on the page and clear
 * it in one click. The list auto-refreshes while generation is still running.
 */
import { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ProductDrawer } from "@/components/pipeline/product-drawer";
import { CONTENT_FIELDS } from "@/lib/issue-catalog";
import { formatNumber } from "@/lib/utils";

type DraftRow = {
  id: string;
  product_id: string;
  product_title: string;
  field_name: string;
  status: string;
  original_value: string | null;
  generated_value: string | null;
  edited_value: string | null;
  original_chars: number;
  generated_chars: number;
  confidence: number | null;
  model_name: string | null;
  validation: { warnings?: string[] } | null;
  created_at: string;
  approved_at: string | null;
};

function stripHtml(html: string | null): string {
  if (!html) return "";
  const div = typeof document !== "undefined" ? document.createElement("div") : null;
  if (!div) return html;
  div.innerHTML = html;
  return div.textContent || "";
}

export function DraftsView({ approved = false }: { approved?: boolean }) {
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
  const jobId = searchParams.get("job_id");

  const [fieldFilter, setFieldFilter] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<DraftRow | null>(null);
  const [editValue, setEditValue] = useState("");
  const [drawerProductId, setDrawerProductId] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(!!jobId);

  const queryKey = [approved ? "approved-drafts" : "drafts", fieldFilter, jobId, page];
  const draftsQuery = useQuery({
    queryKey,
    queryFn: () =>
      api.get<Paged<DraftRow>>(approved ? "/api/drafts/approved" : "/api/drafts", {
        page,
        page_size: 20,
        ...(fieldFilter && { field_name: fieldFilter }),
        ...(jobId && !approved && { job_id: jobId }),
      }),
    refetchInterval: autoRefresh && !approved ? 3000 : false,
  });

  const actionMutation = useMutation({
    mutationFn: ({ action, ids }: { action: "approve" | "reject"; ids: string[] }) =>
      api.post(`/api/drafts/${action}`, { ids }),
    onSuccess: () => {
      setSelected(new Set());
      queryClient.invalidateQueries({ queryKey: ["drafts"] });
      queryClient.invalidateQueries({ queryKey: ["approved-drafts"] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["audit-summary"] });
    },
  });

  const editMutation = useMutation({
    mutationFn: () => {
      if (!editing || !editValue.trim()) throw new Error("Enter a value before saving.");
      return api.post(`/api/drafts/${editing.id}/edit`, { value: editValue.trim() });
    },
    onSuccess: () => {
      setEditing(null);
      queryClient.invalidateQueries({ queryKey: ["drafts"] });
    },
  });

  const rows = draftsQuery.data?.items ?? [];
  const total = draftsQuery.data?.total ?? 0;
  const pages = draftsQuery.data?.pages ?? 1;
  const selectedIds = Array.from(selected);
  const allSelected = rows.length > 0 && rows.every((r) => selected.has(r.id));
  const fieldsInUse = new Set(rows.map((r) => r.field_name));

  return (
    <div className="space-y-4">
      {/* ── Header + bulk actions ───────────────────────────────────────── */}
      <Card className="p-5">
        <p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">
          Step 3 of 4 — Review
        </p>
        <div className="mt-1 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold">
              {approved ? "Approved content" : "Draft review"}
            </h1>
            <p className="mt-1 text-sm text-ink-muted">
              {approved
                ? "Approved values — push them to Shopify or export a CSV from Delivery."
                : `${formatNumber(total)} drafts waiting. Compare original vs. generated and clear the queue fast.`}
            </p>
            {jobId ? (
              <a href="/drafts" className="mt-1 inline-block text-xs text-accent underline underline-offset-4">
                Filtered to one generation job — clear filter
              </a>
            ) : null}
          </div>
          {!approved ? (
            <div className="flex flex-wrap gap-2">
              <Button
                variant="secondary"
                disabled={!selectedIds.length || actionMutation.isPending}
                onClick={() => actionMutation.mutate({ action: "reject", ids: selectedIds })}
              >
                Reject {selectedIds.length || ""}
              </Button>
              <Button
                disabled={!selectedIds.length || actionMutation.isPending}
                onClick={() => actionMutation.mutate({ action: "approve", ids: selectedIds })}
              >
                {actionMutation.isPending
                  ? "Working…"
                  : `Approve ${selectedIds.length || "selected"}`}
              </Button>
            </div>
          ) : null}
        </div>
        {actionMutation.isError ? (
          <p className="mt-3 text-sm text-red-700">{(actionMutation.error as Error).message}</p>
        ) : null}
      </Card>

      {/* ── Field filter tabs ───────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2">
        <button
          className={`rounded-full px-3.5 py-1.5 text-xs font-medium ${
            !fieldFilter ? "bg-accent text-white" : "border border-edge bg-surface-raised text-ink-muted"
          }`}
          onClick={() => {
            setFieldFilter("");
            setPage(1);
          }}
        >
          All fields
        </button>
        {CONTENT_FIELDS.filter((f) => fieldsInUse.has(f.key) || fieldFilter === f.key).map(
          ({ key, label }) => (
            <button
              key={key}
              className={`rounded-full px-3.5 py-1.5 text-xs font-medium ${
                fieldFilter === key
                  ? "bg-accent text-white"
                  : "border border-edge bg-surface-raised text-ink-muted"
              }`}
              onClick={() => {
                setFieldFilter(key);
                setPage(1);
              }}
            >
              {label}
            </button>
          ),
        )}
        {!approved ? (
          <label className="ml-auto flex items-center gap-1.5 text-xs text-ink-muted">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            Auto-refresh (generation running)
          </label>
        ) : null}
      </div>

      {/* ── Review cards ────────────────────────────────────────────────── */}
      {!approved && rows.length ? (
        <label className="flex items-center gap-2 px-1 text-sm text-ink-muted">
          <input
            type="checkbox"
            checked={allSelected}
            onChange={() =>
              setSelected((current) => {
                const next = new Set(current);
                if (allSelected) rows.forEach((r) => next.delete(r.id));
                else rows.forEach((r) => next.add(r.id));
                return next;
              })
            }
          />
          Select all on this page
        </label>
      ) : null}

      <div className="space-y-3">
        {draftsQuery.isLoading ? (
          <Card className="p-6 text-sm text-ink-muted">Loading drafts…</Card>
        ) : null}
        {!draftsQuery.isLoading && !rows.length ? (
          <Card className="p-8 text-center text-sm text-ink-muted">
            {approved
              ? "Nothing approved yet."
              : "No drafts waiting for review. Run a bulk fix from the Content Audit to create some."}
          </Card>
        ) : null}

        {rows.map((row) => {
          const generated = row.edited_value ?? row.generated_value ?? "";
          const isDescription = row.field_name === "description";
          const originalText = isDescription ? stripHtml(row.original_value) : row.original_value;
          const generatedText = isDescription ? stripHtml(generated) : generated;
          const warnings = row.validation?.warnings ?? [];
          return (
            <Card key={row.id} className="p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2.5">
                  {!approved ? (
                    <input
                      type="checkbox"
                      checked={selected.has(row.id)}
                      onChange={() =>
                        setSelected((current) => {
                          const next = new Set(current);
                          if (next.has(row.id)) next.delete(row.id);
                          else next.add(row.id);
                          return next;
                        })
                      }
                    />
                  ) : null}
                  <button
                    className="truncate text-sm font-semibold hover:text-accent"
                    onClick={() => setDrawerProductId(row.product_id)}
                    title="Open full product"
                  >
                    {row.product_title || "Untitled product"}
                  </button>
                  <Badge tone="blue">{row.field_name.replace(/_/g, " ")}</Badge>
                  {row.edited_value ? <Badge tone="violet">edited</Badge> : null}
                  {approved ? <Badge>{row.status}</Badge> : null}
                </div>
                {!approved ? (
                  <div className="flex gap-1.5">
                    <Button
                      variant="ghost"
                      onClick={() => {
                        setEditing(row);
                        setEditValue(row.edited_value ?? row.generated_value ?? "");
                      }}
                    >
                      Edit
                    </Button>
                    <Button
                      variant="secondary"
                      disabled={actionMutation.isPending}
                      onClick={() => actionMutation.mutate({ action: "reject", ids: [row.id] })}
                    >
                      Reject
                    </Button>
                    <Button
                      disabled={actionMutation.isPending}
                      onClick={() => actionMutation.mutate({ action: "approve", ids: [row.id] })}
                    >
                      Approve
                    </Button>
                  </div>
                ) : null}
              </div>

              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                <div className="rounded-xl bg-surface p-3">
                  <p className="text-[10px] uppercase tracking-wide text-ink-faint">
                    Original · {row.original_chars} chars
                  </p>
                  <p
                    className={`mt-1 line-clamp-6 whitespace-pre-wrap text-sm ${
                      originalText ? "text-ink-muted" : "italic text-ink-faint"
                    }`}
                  >
                    {originalText || "empty"}
                  </p>
                </div>
                <div className="rounded-xl border border-accent/25 bg-accent/5 p-3">
                  <p className="text-[10px] uppercase tracking-wide text-ink-faint">
                    Generated · {row.generated_chars} chars
                    {row.model_name ? ` · ${row.model_name}` : ""}
                    {row.confidence !== null
                      ? ` · confidence ${Math.round((row.confidence ?? 0) * 100)}%`
                      : ""}
                  </p>
                  <p className="mt-1 line-clamp-6 whitespace-pre-wrap text-sm">{generatedText}</p>
                </div>
              </div>

              {warnings.length ? (
                <p className="mt-2 text-xs text-amber-700">⚠ {warnings.join(" · ")}</p>
              ) : null}

              {editing?.id === row.id ? (
                <div className="mt-3 rounded-xl border border-edge bg-surface p-3">
                  <textarea
                    className="min-h-28 w-full rounded-lg border border-edge bg-surface-raised px-3 py-2 text-sm"
                    value={editValue}
                    onChange={(e) => setEditValue(e.target.value)}
                  />
                  <div className="mt-2 flex gap-2">
                    <Button disabled={editMutation.isPending} onClick={() => editMutation.mutate()}>
                      {editMutation.isPending ? "Saving…" : "Save edit"}
                    </Button>
                    <Button variant="ghost" onClick={() => setEditing(null)}>
                      Cancel
                    </Button>
                  </div>
                  {editMutation.isError ? (
                    <p className="mt-2 text-sm text-red-700">
                      {(editMutation.error as Error).message}
                    </p>
                  ) : null}
                </div>
              ) : null}
            </Card>
          );
        })}
      </div>

      {/* ── Pagination ──────────────────────────────────────────────────── */}
      {pages > 1 ? (
        <div className="flex items-center justify-between text-sm">
          <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            ← Previous
          </Button>
          <span className="text-ink-muted">
            Page {page} of {pages}
          </span>
          <Button variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>
            Next →
          </Button>
        </div>
      ) : null}

      {draftsQuery.isError ? (
        <Card className="p-4 text-sm text-red-700">{(draftsQuery.error as Error).message}</Card>
      ) : null}

      {/* ── Next step hand-off ──────────────────────────────────────────── */}
      {!approved && total === 0 && !draftsQuery.isLoading ? null : !approved ? (
        <Card className="flex flex-wrap items-center justify-between gap-3 p-4">
          <p className="text-sm text-ink-muted">
            Step 4 — after approving, deliver the changes:
          </p>
          <div className="flex gap-2">
            <a
              href="/exports"
              className="rounded-2xl border border-edge bg-surface-raised px-4 py-2 text-sm font-medium"
            >
              Export CSV
            </a>
            <a
              href="/shopify/push-jobs"
              className="rounded-2xl bg-accent px-4 py-2 text-sm font-medium text-white"
            >
              Push to Shopify →
            </a>
          </div>
        </Card>
      ) : null}

      {drawerProductId ? (
        <ProductDrawer productId={drawerProductId} onClose={() => setDrawerProductId(null)} />
      ) : null}
    </div>
  );
}
