"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/ui/table";
import { KeyValueGrid } from "@/components/ui/key-value-grid";
import { StatCard } from "@/components/ui/stat-card";

export function DashboardView() {
  const dashboard = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.get<Record<string, unknown>>("/api/reports/dashboard"),
  });
  const queues = useQuery({
    queryKey: ["queues"],
    queryFn: () => api.get<Record<string, unknown>>("/api/system/queues"),
  });
  const notifications = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api.get<Record<string, unknown>[]>("/api/system/notifications"),
  });

  const metrics = dashboard.data ?? {};
  const runningJobs = Array.isArray(metrics.running_jobs)
    ? (metrics.running_jobs as Record<string, unknown>[])
    : [];
  const queueItems =
    typeof queues.data?.items === "object" && queues.data?.items
      ? (queues.data.items as Record<string, unknown>)
      : {};
  const workerRows = Array.isArray(queues.data?.workers)
    ? (queues.data?.workers as Record<string, unknown>[])
    : [];

  return (
    <div className="space-y-6">
      <section className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Products"
          value={String(metrics.total_products ?? "—")}
          hint="Total non-deleted products in the platform"
        />
        <StatCard
          label="Workers online"
          value={String(queues.data?.workers_online ?? "—")}
          hint="Live Celery inspect visibility"
        />
        <StatCard
          label="Pending items"
          value={String(queueItems.pending ?? "—")}
          hint="Generation queue backlog"
        />
        <StatCard
          label="Failed items"
          value={String(queueItems.failed ?? "—")}
          hint="Requires retry or operator review"
        />
      </section>

      {dashboard.isLoading ? (
        <Card className="p-6 text-sm text-ink-muted">Loading dashboard metrics...</Card>
      ) : null}

      {dashboard.isError ? (
        <Card className="p-6 text-sm text-red-700">
          {(dashboard.error as Error).message}
        </Card>
      ) : null}

      {!dashboard.isLoading && !dashboard.isError ? (
        <KeyValueGrid title="Metric snapshot" value={metrics} />
      ) : null}

      <DataTable
        title="Running generation jobs"
        subtitle="Recent active or paused jobs from the backend dashboard endpoint."
        columns={[
          { key: "id", label: "Job" },
          { key: "status", label: "Status", type: "status" },
          { key: "batch_id", label: "Batch" },
          { key: "product_count", label: "Products", type: "number" },
          { key: "completed_count", label: "Completed", type: "number" },
          { key: "failed_count", label: "Failed", type: "number" },
        ]}
        rows={runningJobs}
      />

      <DataTable
        title="Workers"
        subtitle="Broker + inspect state exposed by `/api/system/queues`."
        columns={[
          { key: "name", label: "Worker" },
          { key: "active_tasks", label: "Active tasks", type: "number" },
          { key: "pool_size", label: "Pool size", type: "number" },
          { key: "processed", label: "Processed", type: "json" },
        ]}
        rows={workerRows}
      />

      <DataTable
        title="Notifications"
        subtitle="Most recent operator notifications for the signed-in user."
        columns={[
          { key: "kind", label: "Kind", type: "status" },
          { key: "title", label: "Title" },
          { key: "body", label: "Message" },
          { key: "is_read", label: "Read" },
          { key: "created_at", label: "Created", type: "date" },
        ]}
        rows={notifications.data ?? []}
      />
    </div>
  );
}
