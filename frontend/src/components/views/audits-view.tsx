"use client";

/**
 * Content Audit workbench — step 2 of the pipeline.
 *
 * Issues are grouped by type. Each row offers:
 *  - "Fix in bulk"  → one click creates a generation job for every affected
 *                     product with the mapped field(s); progress shows inline
 *                     and hands off to draft review when done.
 *  - "View products" → the products table pre-filtered to that issue, where
 *                      each product opens fully in the detail drawer.
 */
import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { StatCard } from "@/components/ui/stat-card";
import { JobProgress } from "@/components/pipeline/job-progress";
import { ProductDrawer } from "@/components/pipeline/product-drawer";
import { issueInfo } from "@/lib/issue-catalog";
import { formatNumber } from "@/lib/utils";

type AuditSummary = {
  issues_by_severity: Record<string, number>;
  top_issues: { code: string; severity: string; count: number }[];
  products_audited: number;
  total_products: number;
  average_score: number | null;
};

type IssueRow = {
  id: string;
  product_id: string;
  product_title: string;
  code: string;
  severity: string;
  field: string | null;
  message: string;
};

const SEVERITY_ORDER = ["critical", "high", "medium", "low"];

export function AuditsView({ issuesOnly = false }: { issuesOnly?: boolean }) {
  const queryClient = useQueryClient();
  const [fixJobs, setFixJobs] = useState<Record<string, string>>({}); // code -> jobId
  const [drawerProductId, setDrawerProductId] = useState<string | null>(null);
  const [scanKickedOff, setScanKickedOff] = useState(false);

  const summaryQuery = useQuery({
    queryKey: ["audit-summary"],
    queryFn: () => api.get<AuditSummary>("/api/audits/summary"),
    refetchInterval: scanKickedOff ? 2500 : false,
  });

  const issuesQuery = useQuery({
    queryKey: ["audit-issues"],
    queryFn: () =>
      api.get<Paged<IssueRow>>("/api/audits/issues", { page_size: 50 }),
    enabled: issuesOnly,
  });

  const scanMutation = useMutation({
    mutationFn: () => api.post("/api/audits/scan", {}),
    onSuccess: () => {
      setScanKickedOff(true);
      setTimeout(() => setScanKickedOff(false), 60_000);
      queryClient.invalidateQueries({ queryKey: ["audit-summary"] });
    },
  });

  const fixMutation = useMutation({
    mutationFn: async (code: string) => {
      const fields = issueInfo(code).fields;
      const result = await api.post<{ job_id: string }>("/api/generation/jobs", {
        selection: { filters: { issue_code: code } },
        fields,
        options: { skip_products_with_pending_drafts: true },
      });
      return { code, jobId: result.job_id };
    },
    onSuccess: ({ code, jobId }) => {
      setFixJobs((current) => ({ ...current, [code]: jobId }));
    },
  });

  const summary = summaryQuery.data;
  const openIssues = summary
    ? Object.values(summary.issues_by_severity).reduce((a, b) => a + b, 0)
    : 0;
  const sortedIssues = (summary?.top_issues ?? [])
    .slice()
    .sort(
      (a, b) =>
        SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity) ||
        b.count - a.count,
    );

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">
              Step 2 of 4 — Quality
            </p>
            <h1 className="mt-1 text-2xl font-semibold">
              {issuesOnly ? "Issue log" : "Content Audit"}
            </h1>
            <p className="mt-1 text-sm text-ink-muted">
              Every problem found in your catalog, grouped by type — fix each one in bulk with a
              single click, or open any product to fix it fully in place.
            </p>
          </div>
          <Button disabled={scanMutation.isPending} onClick={() => scanMutation.mutate()}>
            {scanMutation.isPending ? "Starting scan…" : "Re-scan all products"}
          </Button>
        </div>
        {scanKickedOff ? (
          <p className="mt-3 text-sm text-emerald-700">
            Scan running — counts below refresh automatically.
          </p>
        ) : null}
        {scanMutation.isError ? (
          <p className="mt-3 text-sm text-red-700">{(scanMutation.error as Error).message}</p>
        ) : null}
      </Card>

      {summary ? (
        <section className="grid gap-3 sm:grid-cols-4">
          <StatCard
            label="Products scanned"
            value={`${formatNumber(summary.products_audited)}/${formatNumber(summary.total_products)}`}
          />
          <StatCard label="Average content score" value={summary.average_score ?? "—"} />
          <StatCard label="Open issues" value={formatNumber(openIssues)} />
          <StatCard
            label="Critical"
            value={formatNumber(summary.issues_by_severity.critical ?? 0)}
          />
        </section>
      ) : null}

      {/* ── Issue types with bulk fixes ─────────────────────────────────── */}
      <Card className="overflow-hidden">
        <div className="border-b border-edge/70 px-6 py-4">
          <h2 className="text-lg font-semibold">Issues by type</h2>
          <p className="mt-0.5 text-sm text-ink-muted">
            &ldquo;Fix in bulk&rdquo; generates draft content for every affected product — nothing
            goes live until you approve it in review.
          </p>
        </div>
        <div className="divide-y divide-edge/60">
          {summaryQuery.isLoading ? (
            <p className="px-6 py-6 text-sm text-ink-muted">Loading audit results…</p>
          ) : null}
          {summary && !sortedIssues.length ? (
            <div className="px-6 py-8 text-sm text-ink-muted">
              No open issues. Import products or re-scan to refresh.
            </div>
          ) : null}
          {sortedIssues.map((issue) => {
            const info = issueInfo(issue.code);
            const jobId = fixJobs[issue.code];
            const fixable = info.fields.length > 0;
            return (
              <div key={`${issue.code}-${issue.severity}`} className="px-6 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <Badge>{issue.severity}</Badge>
                    <div>
                      <p className="text-sm font-medium">{info.label}</p>
                      <p className="text-xs text-ink-muted">
                        {formatNumber(issue.count)} products · {info.action}
                        {fixable ? ` (${info.fields.join(", ")})` : ""}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Link
                      href={`/products?issue_code=${issue.code}`}
                      className="rounded-2xl border border-edge bg-surface-raised px-4 py-2 text-sm font-medium"
                    >
                      View products
                    </Link>
                    {fixable && !jobId ? (
                      <Button
                        disabled={fixMutation.isPending}
                        onClick={() => fixMutation.mutate(issue.code)}
                      >
                        Fix in bulk
                      </Button>
                    ) : null}
                  </div>
                </div>
                {jobId ? (
                  <div className="mt-3">
                    <JobProgress
                      jobId={jobId}
                      title={`Fixing "${info.label}" across affected products`}
                      onDismiss={() =>
                        setFixJobs((current) => {
                          const next = { ...current };
                          delete next[issue.code];
                          return next;
                        })
                      }
                    />
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </Card>
      {fixMutation.isError ? (
        <Card className="p-4 text-sm text-red-700">
          {(fixMutation.error as Error).message}
        </Card>
      ) : null}

      {/* ── Raw issue log (per product) ─────────────────────────────────── */}
      {issuesOnly ? (
        <Card className="overflow-hidden">
          <div className="border-b border-edge/70 px-6 py-4">
            <h2 className="text-lg font-semibold">Latest findings</h2>
            <p className="mt-0.5 text-sm text-ink-muted">
              Click any row to open the product and fix it in place.
            </p>
          </div>
          <div className="divide-y divide-edge/60">
            {(issuesQuery.data?.items ?? []).map((row) => (
              <button
                key={row.id}
                className="flex w-full items-center justify-between gap-3 px-6 py-3 text-left hover:bg-surface"
                onClick={() => setDrawerProductId(row.product_id)}
              >
                <div className="flex min-w-0 items-center gap-3">
                  <Badge>{row.severity}</Badge>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{row.product_title}</p>
                    <p className="truncate text-xs text-ink-muted">{row.message}</p>
                  </div>
                </div>
                <span className="shrink-0 text-xs text-accent">Open →</span>
              </button>
            ))}
            {issuesQuery.data && !issuesQuery.data.items.length ? (
              <p className="px-6 py-6 text-sm text-ink-muted">No unresolved findings.</p>
            ) : null}
          </div>
        </Card>
      ) : null}

      {(summaryQuery.isError || issuesQuery.isError) ? (
        <Card className="p-4 text-sm text-red-700">
          {((summaryQuery.error || issuesQuery.error) as Error).message}
        </Card>
      ) : null}

      {drawerProductId ? (
        <ProductDrawer productId={drawerProductId} onClose={() => setDrawerProductId(null)} />
      ) : null}
    </div>
  );
}
