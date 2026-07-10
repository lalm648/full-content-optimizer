"use client";

/**
 * Live progress card for a generation job. Polls while the job is running and
 * hands the user to the next pipeline step (draft review) when it finishes.
 */
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export type JobDetail = {
  id: string;
  status: string;
  product_count: number;
  completed_count: number;
  failed_count: number;
  skipped_count: number;
  pending_count: number;
  progress: number;
  fields: string[];
  error_message: string | null;
};

const ACTIVE = new Set(["pending", "running", "paused"]);

export function useJobPolling(jobId: string | null) {
  return useQuery({
    queryKey: ["generation-job", jobId],
    queryFn: () => api.get<JobDetail>(`/api/generation/jobs/${jobId}`),
    enabled: !!jobId,
    refetchInterval: (query) =>
      query.state.data && ACTIVE.has(query.state.data.status) ? 2000 : false,
  });
}

export function JobProgress({
  jobId,
  title,
  onDismiss,
}: {
  jobId: string;
  title?: string;
  onDismiss?: () => void;
}) {
  const { data: job, isError, error } = useJobPolling(jobId);

  if (isError) {
    return (
      <div className="rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
        Could not load job progress: {(error as Error).message}
      </div>
    );
  }
  if (!job) {
    return (
      <div className="rounded-2xl border border-edge bg-surface px-4 py-3 text-sm text-ink-muted">
        Starting generation job…
      </div>
    );
  }

  const done = !ACTIVE.has(job.status);
  const finishedOk = job.status === "completed" || job.status === "completed_with_errors";

  return (
    <div className="rounded-2xl border border-edge bg-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Badge>{job.status}</Badge>
          <span className="text-sm font-medium">
            {title ?? `Generating ${job.fields.join(", ")}`}
          </span>
        </div>
        <span className="text-sm text-ink-muted">
          {job.completed_count}/{job.product_count} done
          {job.failed_count ? ` · ${job.failed_count} failed` : ""}
        </span>
      </div>

      <div className="mt-3 h-2 overflow-hidden rounded-full bg-surface-raised">
        <div
          className="h-full rounded-full bg-accent transition-all duration-500"
          style={{ width: `${Math.max(2, job.progress)}%` }}
        />
      </div>

      {job.error_message ? (
        <p className="mt-2 text-sm text-red-700">{job.error_message}</p>
      ) : null}

      {done ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {finishedOk && job.completed_count > 0 ? (
            <Link
              href={`/drafts?job_id=${job.id}`}
              className="rounded-2xl bg-accent px-4 py-2 text-sm font-medium text-white"
            >
              Review {job.completed_count * job.fields.length} generated drafts →
            </Link>
          ) : null}
          {job.failed_count > 0 ? (
            <Link
              href="/generation/jobs"
              className="text-sm text-ink-muted underline underline-offset-4"
            >
              Inspect {job.failed_count} failed products
            </Link>
          ) : null}
          {onDismiss ? (
            <Button variant="ghost" onClick={onDismiss}>
              Dismiss
            </Button>
          ) : null}
        </div>
      ) : (
        <p className="mt-2 text-xs text-ink-faint">
          Drafts appear in review as each product finishes — you can start
          reviewing before the job completes.
        </p>
      )}
    </div>
  );
}
