"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/ui/table";

type Store = { id: string; name: string; shopify: { is_connected: boolean } | null };
type PushJob = { id: string; status: string; product_count: number; completed_count: number; failed_count: number; created_at: string };

export function ShopifyPushView() {
  const queryClient = useQueryClient();
  const [storeId, setStoreId] = useState("");
  const storesQuery = useQuery({ queryKey: ["push-stores"], queryFn: () => api.get<Store[]>("/api/stores") });
  const jobsQuery = useQuery({ queryKey: ["push-jobs"], queryFn: () => api.get<Paged<PushJob>>("/api/shopify/push-jobs") });
  const pushMutation = useMutation({
    mutationFn: () => {
      if (!storeId) throw new Error("Choose a connected store.");
      return api.post("/api/shopify/push", { store_id: storeId });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["push-jobs"] }),
  });

  return (
    <div className="space-y-4">
      <Card className="p-5"><p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">Shopify</p><div className="mt-1 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between"><div><h1 className="text-2xl font-semibold">Push jobs</h1><p className="mt-1 text-sm text-ink-muted">Push approved fields only. Draft approval and Shopify writeback remain separate safety steps.</p></div><div className="flex gap-2"><select className="rounded-xl border border-edge bg-surface px-3 py-2 text-sm" value={storeId} onChange={(event) => setStoreId(event.target.value)}><option value="">Choose connected store</option>{(storesQuery.data ?? []).filter((store) => store.shopify?.is_connected).map((store) => <option key={store.id} value={store.id}>{store.name}</option>)}</select><Button disabled={pushMutation.isPending} onClick={() => pushMutation.mutate()}>{pushMutation.isPending ? "Queueing..." : "Push approved"}</Button></div></div>{pushMutation.isError ? <p className="mt-3 text-sm text-red-700">{(pushMutation.error as Error).message}</p> : null}</Card>
      <DataTable title="Shopify update history" subtitle="Queued approved-field updates and their worker progress." columns={[{ key: "id", label: "Job" }, { key: "status", label: "Status", type: "status" }, { key: "product_count", label: "Products", type: "number" }, { key: "completed_count", label: "Completed", type: "number" }, { key: "failed_count", label: "Failed", type: "number" }, { key: "created_at", label: "Created", type: "date" }]} rows={jobsQuery.data?.items ?? []} />
      {jobsQuery.isError ? <Card className="p-4 text-sm text-red-700">{(jobsQuery.error as Error).message}</Card> : null}
    </div>
  );
}
