"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/ui/table";

type DuplicateRow = { id: string; kind: string; resolution: string; similarity_score: number | null; products: { id: string; title: string }[]; evidence: unknown };
type HandleRow = { product_id: string; title: string; current_handle: string | null; issues: string[]; current_url: string | null };

export function QualityActionsView({ handles = false }: { handles?: boolean }) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: [handles ? "handle-issues" : "duplicate-groups"],
    queryFn: () => api.get<Paged<HandleRow> | Paged<DuplicateRow>>(handles ? "/api/handles/issues" : "/api/duplicates"),
  });
  const actionMutation = useMutation({
    mutationFn: ({ id, action }: { id: string; action: string }) => handles
      ? api.post("/api/handles/propose", { product_ids: [id], create_redirects: true })
      : api.post(`/api/duplicates/${id}/${action}`, {}),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: [handles ? "handle-issues" : "duplicate-groups"] }),
  });
  const scanMutation = useMutation({
    mutationFn: () => api.post(handles ? "/api/handles/propose" : "/api/duplicates/scan", handles ? { product_ids: (query.data as Paged<HandleRow> | undefined)?.items.map((row) => row.product_id) ?? [], create_redirects: true } : {}),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: [handles ? "handle-issues" : "duplicate-groups"] }),
  });
  const rows = query.data?.items ?? [];

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div><p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">{handles ? "SEO" : "Quality"}</p><h1 className="mt-1 text-2xl font-semibold">{handles ? "Handle issues" : "Duplicate groups"}</h1><p className="mt-1 text-sm text-ink-muted">{handles ? "Generate collision-safe handle proposals and review them as normal drafts." : "Scan the catalog, inspect evidence, and resolve duplicate groups before publishing."}</p></div>
          <Button disabled={scanMutation.isPending} onClick={() => scanMutation.mutate()}>{scanMutation.isPending ? "Queueing..." : handles ? "Propose handles" : "Scan duplicates"}</Button>
        </div>
        {scanMutation.isError ? <p className="mt-3 text-sm text-red-700">{(scanMutation.error as Error).message}</p> : null}
      </Card>
      {handles ? (
        <DataTable
          title="Handle repair queue"
          subtitle={`${rows.length} products on this page`}
          columns={[
            { key: "title", label: "Product" },
            { key: "current_handle", label: "Current handle" },
            { key: "issues", label: "Issues", render: (row) => <div className="flex flex-wrap gap-1">{row.issues.map((issue) => <Badge key={issue}>{issue}</Badge>)}</div> },
            { key: "product_id", label: "Action", render: (row) => <Button variant="secondary" onClick={() => actionMutation.mutate({ id: row.product_id, action: "propose" })}>Propose</Button> },
          ]}
          rows={rows as HandleRow[]}
        />
      ) : (
        <DataTable
          title="Unresolved groups"
          subtitle={`${rows.length} groups on this page`}
          columns={[
            { key: "kind", label: "Kind", type: "status" },
            { key: "resolution", label: "Resolution", type: "status" },
            { key: "similarity_score", label: "Similarity", type: "number" },
            { key: "products", label: "Products", render: (row) => <div className="space-y-1">{row.products.map((product) => <div key={product.id} className="text-sm">{product.title}</div>)}</div> },
            { key: "id", label: "Action", render: (row) => <div className="flex gap-1"><Button variant="secondary" onClick={() => actionMutation.mutate({ id: row.id, action: "not-duplicate" })}>Keep separate</Button><Button variant="ghost" onClick={() => actionMutation.mutate({ id: row.id, action: "keep-both" })}>Keep both</Button></div> },
          ]}
          rows={rows as DuplicateRow[]}
        />
      )}
      {query.isLoading ? <Card className="p-4 text-sm text-ink-muted">Loading queue...</Card> : null}
      {query.isError ? <Card className="p-4 text-sm text-red-700">{(query.error as Error).message}</Card> : null}
    </div>
  );
}
