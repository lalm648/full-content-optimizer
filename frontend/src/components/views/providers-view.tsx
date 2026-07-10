"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

type Provider = { id: string; name: string; kind: string; base_url: string | null; health: string; is_active: boolean; models: { display_name: string }[] };
const providerKinds = ["ollama", "openai_compatible", "openai", "anthropic", "google_gemini", "huggingface_inference"];

export function ProvidersView() {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [kind, setKind] = useState("openai_compatible");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const providersQuery = useQuery({ queryKey: ["providers"], queryFn: () => api.get<Provider[]>("/api/models/providers") });
  const createMutation = useMutation({
    mutationFn: () => {
      if (!name.trim()) throw new Error("Enter a provider name.");
      return api.post("/api/models/providers", { name: name.trim(), kind, base_url: baseUrl || undefined, api_key: apiKey || undefined });
    },
    onSuccess: () => { setName(""); setBaseUrl(""); setApiKey(""); queryClient.invalidateQueries({ queryKey: ["providers"] }); queryClient.invalidateQueries({ queryKey: ["generation-models"] }); },
  });
  const testMutation = useMutation({ mutationFn: (id: string) => api.post(`/api/models/providers/${id}/test`), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["providers"] }) });

  return (
    <div className="space-y-4">
      <Card className="p-5"><p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">AI control</p><h1 className="mt-1 text-2xl font-semibold">Providers</h1><p className="mt-1 text-sm text-ink-muted">Configure the services used by generation workers. Secrets are encrypted by the backend and never displayed.</p><div className="mt-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4"><input className="rounded-xl border border-edge bg-surface px-3 py-2 text-sm" placeholder="Provider name" value={name} onChange={(event) => setName(event.target.value)} /><select className="rounded-xl border border-edge bg-surface px-3 py-2 text-sm" value={kind} onChange={(event) => setKind(event.target.value)}>{providerKinds.map((value) => <option key={value} value={value}>{value}</option>)}</select><input className="rounded-xl border border-edge bg-surface px-3 py-2 text-sm" placeholder="Base URL" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} /><input className="rounded-xl border border-edge bg-surface px-3 py-2 text-sm" type="password" placeholder="API key" value={apiKey} onChange={(event) => setApiKey(event.target.value)} /></div><Button className="mt-3" disabled={createMutation.isPending} onClick={() => createMutation.mutate()}>Add provider</Button>{createMutation.isError ? <p className="mt-2 text-sm text-red-700">{(createMutation.error as Error).message}</p> : null}</Card>
      <div className="grid gap-3 md:grid-cols-2">{(providersQuery.data ?? []).map((provider) => <Card key={provider.id} className="p-5"><div className="flex items-start justify-between gap-3"><div><h2 className="font-semibold">{provider.name}</h2><p className="mt-1 text-xs text-ink-muted">{provider.kind} · {provider.base_url || "No base URL"}</p></div><Badge>{provider.health || "unknown"}</Badge></div><p className="mt-3 text-sm text-ink-muted">{provider.models.length} model{provider.models.length === 1 ? "" : "s"} configured</p><Button className="mt-3" variant="secondary" disabled={testMutation.isPending} onClick={() => testMutation.mutate(provider.id)}>Test connection</Button></Card>)}</div>
      {providersQuery.isError ? <Card className="p-4 text-sm text-red-700">{(providersQuery.error as Error).message}</Card> : null}
      {testMutation.isError ? <Card className="p-4 text-sm text-red-700">{(testMutation.error as Error).message}</Card> : null}
    </div>
  );
}
