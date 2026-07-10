"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

type StoreRow = {
  id: string;
  name: string;
  platform: string;
  default_language: string;
  default_market: string;
  is_active: boolean;
  product_count: number;
  shopify: { shop_domain: string; is_connected: boolean; sync_status: string; products_synced: number } | null;
};

export function StoresView() {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [market, setMarket] = useState("US");
  const storesQuery = useQuery({ queryKey: ["stores"], queryFn: () => api.get<StoreRow[]>("/api/stores") });
  const createMutation = useMutation({
    mutationFn: () => {
      if (!name.trim()) throw new Error("Enter a store name.");
      return api.post("/api/stores", { name: name.trim(), default_market: market, default_language: "en" });
    },
    onSuccess: () => { setName(""); queryClient.invalidateQueries({ queryKey: ["stores"] }); },
  });
  const syncMutation = useMutation({
    mutationFn: ({ id, mode }: { id: string; mode: "full" | "incremental" }) => api.post(`/api/stores/${id}/shopify/sync/${mode}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["stores"] }),
  });

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">Shopify</p>
        <h1 className="mt-1 text-2xl font-semibold">Stores</h1>
        <p className="mt-1 text-sm text-ink-muted">Create storefront workspaces and monitor their sync state.</p>
        <div className="mt-4 flex flex-col gap-2 sm:flex-row">
          <input className="flex-1 rounded-xl border border-edge bg-surface px-3 py-2 text-sm" placeholder="Store name" value={name} onChange={(event) => setName(event.target.value)} />
          <input className="w-28 rounded-xl border border-edge bg-surface px-3 py-2 text-sm" placeholder="Market" value={market} onChange={(event) => setMarket(event.target.value)} />
          <Button disabled={createMutation.isPending} onClick={() => createMutation.mutate()}>Add store</Button>
        </div>
        {createMutation.isError ? <p className="mt-2 text-sm text-red-700">{(createMutation.error as Error).message}</p> : null}
      </Card>
      <div className="grid gap-3 md:grid-cols-2">
        {(storesQuery.data ?? []).map((store) => (
          <Card key={store.id} className="p-5">
            <div className="flex items-start justify-between gap-3"><div><h2 className="font-semibold">{store.name}</h2><p className="mt-1 text-xs text-ink-muted">{store.default_market} · {store.default_language}</p></div><Badge>{store.is_active ? "active" : "inactive"}</Badge></div>
            <div className="mt-4 grid grid-cols-2 gap-2 text-sm"><div className="rounded-xl bg-surface px-3 py-2"><span className="block text-xs text-ink-faint">Products</span>{store.product_count}</div><div className="rounded-xl bg-surface px-3 py-2"><span className="block text-xs text-ink-faint">Shopify</span>{store.shopify?.is_connected ? "connected" : "not connected"}</div></div>
            <div className="mt-4 flex gap-2"><Button variant="secondary" disabled={!store.shopify?.is_connected || syncMutation.isPending} onClick={() => syncMutation.mutate({ id: store.id, mode: "incremental" })}>Incremental sync</Button><Button variant="ghost" disabled={!store.shopify?.is_connected || syncMutation.isPending} onClick={() => syncMutation.mutate({ id: store.id, mode: "full" })}>Full sync</Button></div>
          </Card>
        ))}
      </div>
      {storesQuery.isLoading ? <Card className="p-4 text-sm text-ink-muted">Loading stores...</Card> : null}
      {storesQuery.isError ? <Card className="p-4 text-sm text-red-700">{(storesQuery.error as Error).message}</Card> : null}
      {syncMutation.isError ? <Card className="p-4 text-sm text-red-700">{(syncMutation.error as Error).message}</Card> : null}
    </div>
  );
}
