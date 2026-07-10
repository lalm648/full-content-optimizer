"use client";

/**
 * Product workbench — the scanned list. Arrives pre-filtered from the Content
 * Audit ("View products" on an issue), supports its own filters, and every row
 * opens the full product drawer (all fields, images/ALT, issues, drafts).
 * Select rows → generate chosen fields in bulk; progress shows inline and
 * hands off to draft review.
 */
import { useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { JobProgress } from "@/components/pipeline/job-progress";
import { ProductDrawer } from "@/components/pipeline/product-drawer";
import { CONTENT_FIELDS, issueInfo } from "@/lib/issue-catalog";
import { formatNumber, scoreTone } from "@/lib/utils";

type ProductRow = {
  id: string;
  title: string | null;
  handle: string | null;
  vendor: string | null;
  product_type: string | null;
  image: string | null;
  sku: string | null;
  variant_count: number;
  image_count: number;
  missing_alt_count: number;
  has_description: boolean;
  has_seo_title: boolean;
  has_meta_description: boolean;
  content_score: number | null;
  content_status: string | null;
  draft_count: number;
  updated_at: string;
};

const MISSING_FILTERS = [
  { key: "", label: "All products" },
  { key: "description", label: "Missing description" },
  { key: "seo_title", label: "Missing SEO title" },
  { key: "meta_description", label: "Missing meta description" },
  { key: "alt_text", label: "Missing ALT text" },
  { key: "handle", label: "Missing handle" },
  { key: "tags", label: "Missing tags" },
];

const DEFAULT_BULK_FIELDS = ["title", "description", "seo_title", "meta_description"];

export function ProductsView() {
  const searchParams = useSearchParams();
  const issueCode = searchParams.get("issue_code") ?? "";

  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [missing, setMissing] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkFields, setBulkFields] = useState<Set<string>>(new Set(DEFAULT_BULK_FIELDS));
  const [showFieldPicker, setShowFieldPicker] = useState(false);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [drawerProductId, setDrawerProductId] = useState<string | null>(null);

  const params: Record<string, unknown> = { page, page_size: 25 };
  if (search) params.search = search;
  if (missing) params.missing = [missing];
  if (issueCode) params.issue_code = issueCode;

  const productsQuery = useQuery({
    queryKey: ["products", search, missing, issueCode, page],
    queryFn: () => api.get<Paged<ProductRow>>("/api/products", params),
  });

  const rows = productsQuery.data?.items ?? [];
  const total = productsQuery.data?.total ?? 0;
  const pages = productsQuery.data?.pages ?? 1;
  const allOnPageSelected = rows.length > 0 && rows.every((r) => selected.has(r.id));

  const bulkGenerate = useMutation({
    mutationFn: (payload: { product_ids?: string[]; useFilter?: boolean }) =>
      api.post<{ job_id: string }>("/api/generation/jobs", {
        selection: payload.useFilter
          ? {
              filters: {
                ...(search && { search }),
                ...(missing && { missing: [missing] }),
                ...(issueCode && { issue_code: issueCode }),
              },
            }
          : { product_ids: payload.product_ids },
        fields: Array.from(bulkFields),
        options: { skip_products_with_pending_drafts: true },
      }),
    onSuccess: (data) => {
      setActiveJobId(data.job_id);
      setSelected(new Set());
      setShowFieldPicker(false);
    },
  });

  const issueLabel = useMemo(
    () => (issueCode ? issueInfo(issueCode).label : null),
    [issueCode],
  );

  function toggleAllOnPage() {
    setSelected((current) => {
      const next = new Set(current);
      if (allOnPageSelected) rows.forEach((r) => next.delete(r.id));
      else rows.forEach((r) => next.add(r.id));
      return next;
    });
  }

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">Catalog</p>
        <h1 className="mt-1 text-2xl font-semibold">
          {issueLabel ? `Products with: ${issueLabel}` : "Products"}
        </h1>
        <p className="mt-1 text-sm text-ink-muted">
          {issueLabel
            ? "Pre-filtered from the Content Audit. Open any product to fix it fully, or select rows and generate in bulk."
            : "Click any product to see everything — title, description, SEO, handle, images with ALT text — and fix it in place."}
        </p>
        {issueLabel ? (
          <a
            href="/products"
            className="mt-2 inline-block text-sm text-accent underline underline-offset-4"
          >
            Clear issue filter
          </a>
        ) : null}
      </Card>

      {/* ── Filters ─────────────────────────────────────────────────────── */}
      <Card className="p-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-end">
          <label className="block flex-1">
            <span className="mb-1.5 block text-xs text-ink-muted">
              Search title, handle, vendor, SKU
            </span>
            <input
              className="w-full rounded-2xl border border-edge bg-surface-raised px-4 py-2.5 text-sm"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  setSearch(searchInput);
                  setPage(1);
                }
              }}
              placeholder="Search…"
            />
          </label>
          <label className="block">
            <span className="mb-1.5 block text-xs text-ink-muted">Content gap</span>
            <select
              className="rounded-2xl border border-edge bg-surface-raised px-4 py-2.5 text-sm"
              value={missing}
              onChange={(e) => {
                setMissing(e.target.value);
                setPage(1);
              }}
            >
              {MISSING_FILTERS.map((f) => (
                <option key={f.key} value={f.key}>
                  {f.label}
                </option>
              ))}
            </select>
          </label>
          <Button
            onClick={() => {
              setSearch(searchInput);
              setPage(1);
            }}
          >
            Search
          </Button>
        </div>
      </Card>

      {/* ── Bulk action bar ─────────────────────────────────────────────── */}
      {(selected.size > 0 || showFieldPicker) && (
        <Card className="p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm">
              <span className="font-semibold">{selected.size}</span> selected
              {total > selected.size && (search || missing || issueCode) ? (
                <button
                  className="ml-3 text-accent underline underline-offset-4"
                  onClick={() => bulkGenerate.mutate({ useFilter: true })}
                  disabled={bulkGenerate.isPending}
                >
                  or generate for all {formatNumber(total)} filtered products
                </button>
              ) : null}
            </p>
            <div className="flex items-center gap-2">
              <Button variant="secondary" onClick={() => setShowFieldPicker((v) => !v)}>
                Fields: {Array.from(bulkFields).length} selected
              </Button>
              <Button
                disabled={!selected.size || !bulkFields.size || bulkGenerate.isPending}
                onClick={() => bulkGenerate.mutate({ product_ids: Array.from(selected) })}
              >
                {bulkGenerate.isPending ? "Starting…" : `Generate for ${selected.size} selected`}
              </Button>
            </div>
          </div>
          {showFieldPicker ? (
            <div className="mt-3 flex flex-wrap gap-2">
              {CONTENT_FIELDS.map(({ key, label }) => {
                const on = bulkFields.has(key);
                return (
                  <button
                    key={key}
                    className={`rounded-full px-3 py-1.5 text-xs font-medium transition ${
                      on
                        ? "bg-accent text-white"
                        : "border border-edge bg-surface-raised text-ink-muted"
                    }`}
                    onClick={() =>
                      setBulkFields((current) => {
                        const next = new Set(current);
                        if (next.has(key)) next.delete(key);
                        else next.add(key);
                        return next;
                      })
                    }
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          ) : null}
          {bulkGenerate.isError ? (
            <p className="mt-2 text-sm text-red-700">{(bulkGenerate.error as Error).message}</p>
          ) : null}
        </Card>
      )}

      {activeJobId ? (
        <JobProgress jobId={activeJobId} onDismiss={() => setActiveJobId(null)} />
      ) : null}

      {/* ── Product list ────────────────────────────────────────────────── */}
      <Card className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-edge/70 px-5 py-3">
          <label className="flex items-center gap-2 text-sm text-ink-muted">
            <input type="checkbox" checked={allOnPageSelected} onChange={toggleAllOnPage} />
            Select page
          </label>
          <span className="text-sm text-ink-muted">{formatNumber(total)} products</span>
        </div>

        <div className="divide-y divide-edge/60">
          {productsQuery.isLoading ? (
            <p className="px-5 py-8 text-sm text-ink-muted">Loading products…</p>
          ) : null}
          {!productsQuery.isLoading && !rows.length ? (
            <div className="px-5 py-10 text-center text-sm text-ink-muted">
              No products match. Import a file or adjust the filters.
            </div>
          ) : null}
          {rows.map((row) => (
            <div key={row.id} className="flex items-center gap-3 px-5 py-3 hover:bg-surface">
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
              {row.image ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={row.image} alt="" className="h-11 w-11 rounded-lg object-cover" />
              ) : (
                <div className="flex h-11 w-11 items-center justify-center rounded-lg bg-surface text-[10px] text-ink-faint">
                  no img
                </div>
              )}
              <button
                className="min-w-0 flex-1 text-left"
                onClick={() => setDrawerProductId(row.id)}
              >
                <p className="truncate text-sm font-medium">{row.title || "Untitled"}</p>
                <p className="truncate text-xs text-ink-muted">
                  {[row.vendor, row.product_type, row.sku].filter(Boolean).join(" · ") || "—"}
                </p>
              </button>
              <div className="hidden shrink-0 items-center gap-1.5 md:flex">
                {!row.has_description ? <Badge tone="red">no desc</Badge> : null}
                {!row.has_seo_title ? <Badge tone="amber">no SEO</Badge> : null}
                {row.missing_alt_count > 0 ? (
                  <Badge tone="amber">{row.missing_alt_count} no ALT</Badge>
                ) : null}
                {row.draft_count > 0 ? <Badge tone="blue">{row.draft_count} drafts</Badge> : null}
              </div>
              <div className="w-14 shrink-0 text-right">
                {row.content_score !== null ? (
                  <Badge tone={scoreTone(row.content_score)}>
                    {Math.round(row.content_score)}
                  </Badge>
                ) : (
                  <span className="text-xs text-ink-faint">—</span>
                )}
              </div>
              <button
                className="shrink-0 text-xs font-medium text-accent"
                onClick={() => setDrawerProductId(row.id)}
              >
                Open →
              </button>
            </div>
          ))}
        </div>

        {pages > 1 ? (
          <div className="flex items-center justify-between border-t border-edge/70 px-5 py-3 text-sm">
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
      </Card>

      {productsQuery.isError ? (
        <Card className="p-4 text-sm text-red-700">
          {(productsQuery.error as Error).message}
        </Card>
      ) : null}

      {drawerProductId ? (
        <ProductDrawer productId={drawerProductId} onClose={() => setDrawerProductId(null)} />
      ) : null}
    </div>
  );
}
