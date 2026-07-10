"use client";

/**
 * Import pipeline, step by step in one screen:
 *   1. Upload  →  starts the import automatically (no second click)
 *   2. Import  →  live row/product progress, polled until complete
 *   3. Scan    →  runs automatically after import; live issue counts
 *   4. Next    →  "Review issues" / "Browse products" hand-off buttons
 */
import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/table";
import { formatBytes, formatDate, formatNumber } from "@/lib/utils";

type BatchDetail = {
  id: string;
  status: string;
  total_rows: number;
  processed_rows: number;
  products: number;
  variants: number;
  images: number;
  error_count: number;
  errors: { row?: number; error: string }[];
  completed_at: string | null;
};

type ImportFileRow = {
  id: string;
  filename: string;
  size_bytes: number;
  is_shopify_format: boolean;
  columns: number;
  created_at: string;
  batches: {
    id: string;
    status: string;
    total_rows: number | null;
    processed_rows: number | null;
    products: number | null;
    errors: number | null;
  }[];
};

type AuditSummary = {
  issues_by_severity: Record<string, number>;
  products_audited: number;
  total_products: number;
};

const BATCH_ACTIVE = new Set(["pending", "running"]);

export function ImportsView() {
  const queryClient = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [activeBatchId, setActiveBatchId] = useState<string | null>(null);
  const [uploadedName, setUploadedName] = useState<string | null>(null);

  const importsQuery = useQuery({
    queryKey: ["imports"],
    queryFn: () => api.get<Paged<ImportFileRow>>("/api/imports"),
  });

  // ── Step 1+2: upload, then immediately start the import ────────────────
  const uploadAndStart = useMutation({
    mutationFn: async () => {
      if (!file) throw new Error("Choose a file first.");
      const formData = new FormData();
      formData.append("file", file);
      const uploaded = await api.upload<{ id: string; filename: string }>(
        "/api/imports/upload",
        formData,
      );
      const started = await api.post<{ batch_id: string }>(
        `/api/imports/${uploaded.id}/start`,
      );
      return { uploaded, batchId: started.batch_id };
    },
    onSuccess: ({ uploaded, batchId }) => {
      setUploadedName(uploaded.filename);
      setActiveBatchId(batchId);
      queryClient.invalidateQueries({ queryKey: ["imports"] });
    },
  });

  // ── Step 2: poll batch progress until it completes ─────────────────────
  const batchQuery = useQuery({
    queryKey: ["import-batch", activeBatchId],
    queryFn: () => api.get<BatchDetail>(`/api/imports/batches/${activeBatchId}`),
    enabled: !!activeBatchId,
    refetchInterval: (query) =>
      !query.state.data || BATCH_ACTIVE.has(query.state.data.status) ? 1200 : false,
  });
  const batch = batchQuery.data ?? null;
  const importing = !!batch && BATCH_ACTIVE.has(batch.status);
  const imported = !!batch && !BATCH_ACTIVE.has(batch.status);

  // ── Step 3: scan runs automatically after import; poll issue counts ────
  const auditQuery = useQuery({
    queryKey: ["audit-summary"],
    queryFn: () => api.get<AuditSummary>("/api/audits/summary"),
    enabled: imported,
    refetchInterval: (query) => {
      const s = query.state.data;
      if (!s || !batch) return 2000;
      // keep polling until every imported product has been audited
      return s.products_audited < s.total_products ? 2000 : false;
    },
  });
  const audit = auditQuery.data ?? null;
  const scanDone = !!audit && audit.products_audited >= audit.total_products && audit.total_products > 0;
  const openIssues = audit
    ? Object.values(audit.issues_by_severity).reduce((a, b) => a + b, 0)
    : 0;

  const progressPct = batch?.total_rows
    ? Math.round((batch.processed_rows / batch.total_rows) * 100)
    : batch?.processed_rows
      ? 50
      : 5;

  return (
    <div className="space-y-6">
      <Card className="p-6">
        <p className="text-xs uppercase tracking-[0.3em] text-ink-faint">Step 1 of 4 — Ingestion</p>
        <h1 className="mt-2 text-3xl font-semibold">Import products</h1>
        <p className="mt-3 max-w-3xl text-sm text-ink-muted">
          Upload a Shopify or catalog CSV/Excel file. The import starts immediately, the content
          scan runs automatically afterwards, and you continue straight into fixing issues.
        </p>
      </Card>

      {/* ── Upload ──────────────────────────────────────────────────────── */}
      <Card className="p-6">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end">
          <label className="block flex-1">
            <span className="mb-2 block text-sm text-ink-muted">CSV, TSV, TXT, XLS, XLSX</span>
            <input
              className="w-full rounded-2xl border border-edge bg-surface-raised px-4 py-3"
              type="file"
              accept=".csv,.tsv,.txt,.xls,.xlsx"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <Button
            disabled={!file || uploadAndStart.isPending || importing}
            onClick={() => uploadAndStart.mutate()}
          >
            {uploadAndStart.isPending ? "Uploading…" : "Upload & import"}
          </Button>
        </div>
        {uploadAndStart.isError ? (
          <div className="mt-4 rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
            {(uploadAndStart.error as Error).message}
          </div>
        ) : null}
      </Card>

      {/* ── Live pipeline status ────────────────────────────────────────── */}
      {activeBatchId ? (
        <Card className="p-6">
          <h2 className="text-lg font-semibold">
            {uploadedName ?? "Import"} — pipeline
          </h2>

          {/* Import step */}
          <div className="mt-4 rounded-2xl border border-edge bg-surface p-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Badge>{batch?.status ?? "starting"}</Badge>
                <span className="text-sm font-medium">
                  {importing ? "Importing rows…" : imported ? "Import complete" : "Starting…"}
                </span>
              </div>
              {batch ? (
                <span className="text-sm text-ink-muted">
                  {formatNumber(batch.processed_rows)} rows · {formatNumber(batch.products)}{" "}
                  products · {formatNumber(batch.variants)} variants
                </span>
              ) : null}
            </div>
            <div className="mt-3 h-2 overflow-hidden rounded-full bg-surface-raised">
              <div
                className={`h-full rounded-full transition-all duration-500 ${
                  imported ? "bg-emerald-500" : "bg-accent"
                }`}
                style={{ width: `${imported ? 100 : Math.max(5, progressPct)}%` }}
              />
            </div>
            {batch?.error_count ? (
              <details className="mt-2 text-sm text-amber-700">
                <summary className="cursor-pointer">
                  {batch.error_count} row(s) had problems (import continued)
                </summary>
                <ul className="mt-1 list-inside list-disc text-xs">
                  {(batch.errors ?? []).slice(0, 10).map((e, i) => (
                    <li key={i}>
                      row {e.row}: {e.error}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </div>

          {/* Scan step */}
          {imported ? (
            <div className="mt-3 rounded-2xl border border-edge bg-surface p-4">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Badge tone={scanDone ? "green" : "amber"}>
                    {scanDone ? "scan complete" : "scanning"}
                  </Badge>
                  <span className="text-sm font-medium">
                    {scanDone
                      ? `Content scan found ${formatNumber(openIssues)} open issues`
                      : "Content scan running automatically…"}
                  </span>
                </div>
                {audit ? (
                  <span className="text-sm text-ink-muted">
                    {formatNumber(audit.products_audited)}/{formatNumber(audit.total_products)}{" "}
                    products scanned
                  </span>
                ) : null}
              </div>
              {audit && scanDone ? (
                <div className="mt-2 flex flex-wrap gap-2">
                  {Object.entries(audit.issues_by_severity).map(([sev, n]) => (
                    <Badge key={sev}>{sev}: {n}</Badge>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          {/* Next step hand-off */}
          {imported ? (
            <div className="mt-4 flex flex-wrap gap-2">
              <Link
                href="/audits/summary"
                className="rounded-2xl bg-accent px-5 py-2.5 text-sm font-medium text-white"
              >
                {scanDone ? `Review ${formatNumber(openIssues)} issues →` : "Open Content Audit →"}
              </Link>
              <Link
                href="/products"
                className="rounded-2xl border border-edge bg-surface-raised px-5 py-2.5 text-sm font-medium"
              >
                Browse imported products
              </Link>
            </div>
          ) : null}
        </Card>
      ) : null}

      {/* ── History ─────────────────────────────────────────────────────── */}
      <DataTable
        title="Import history"
        subtitle="Every uploaded file with its latest batch state."
        columns={[
          { key: "filename", label: "File" },
          { key: "size_bytes", label: "Size", type: "bytes" },
          {
            key: "is_shopify_format",
            label: "Format",
            render: (row) => <Badge>{row.is_shopify_format ? "shopify" : "custom"}</Badge>,
          },
          {
            key: "batches",
            label: "Latest batch",
            render: (row) => {
              const b = row.batches?.[0];
              if (!b) return <span className="text-ink-muted">Not started</span>;
              return (
                <div className="space-y-1">
                  <Badge>{b.status}</Badge>
                  <div className="text-xs text-ink-muted">
                    {b.products ?? 0} products · {b.processed_rows ?? 0} rows
                    {b.errors ? ` · ${b.errors} errors` : ""}
                  </div>
                </div>
              );
            },
          },
          { key: "created_at", label: "Uploaded", type: "date" },
          {
            key: "id",
            label: "",
            render: (row) => {
              const b = row.batches?.[0];
              if (b && BATCH_ACTIVE.has(b.status)) {
                return (
                  <Button variant="secondary" onClick={() => setActiveBatchId(b.id)}>
                    Watch progress
                  </Button>
                );
              }
              return (
                <Link
                  className="text-sm text-accent underline underline-offset-4"
                  href="/products"
                >
                  View products
                </Link>
              );
            },
          },
        ]}
        rows={importsQuery.data?.items ?? []}
      />

      {importsQuery.isLoading ? (
        <Card className="p-6 text-sm text-ink-muted">Loading imports…</Card>
      ) : null}
      {importsQuery.isError ? (
        <Card className="p-6 text-sm text-red-700">{(importsQuery.error as Error).message}</Card>
      ) : null}
    </div>
  );
}
