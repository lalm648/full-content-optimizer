"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

type Rule = { id: string; name: string; mode: string; schedule: string; is_active: boolean; checks: string[]; fields_to_generate: string[]; last_run_at: string | null };
const checks = ["missing_description", "missing_seo", "missing_alt_text", "weak_title", "weak_handle", "low_score", "missing_category", "stale_products"];

export function SmartWorkerView() {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [selectedChecks, setSelectedChecks] = useState(["missing_description", "missing_seo"]);
  const rulesQuery = useQuery({ queryKey: ["smart-rules"], queryFn: () => api.get<Rule[]>("/api/smart-worker/rules") });
  const createMutation = useMutation({
    mutationFn: () => {
      if (!name.trim()) throw new Error("Enter a rule name.");
      return api.post("/api/smart-worker/rules", { name: name.trim(), mode: "audit_only", schedule: "daily", checks: selectedChecks, fields_to_generate: [], max_drafts_per_run: 200 });
    },
    onSuccess: () => { setName(""); queryClient.invalidateQueries({ queryKey: ["smart-rules"] }); },
  });
  const runMutation = useMutation({ mutationFn: (id: string) => api.post(`/api/smart-worker/rules/${id}/run`), onSuccess: () => queryClient.invalidateQueries({ queryKey: ["smart-rules"] }) });

  return (
    <div className="space-y-4">
      <Card className="p-5"><p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">Automation</p><h1 className="mt-1 text-2xl font-semibold">Smart Worker rules</h1><p className="mt-1 text-sm text-ink-muted">Schedule audits and controlled draft generation against recurring catalog problems.</p><div className="mt-4 flex gap-2"><input className="flex-1 rounded-xl border border-edge bg-surface px-3 py-2 text-sm" placeholder="Rule name" value={name} onChange={(event) => setName(event.target.value)} /><Button disabled={createMutation.isPending} onClick={() => createMutation.mutate()}>Create rule</Button></div><div className="mt-3 flex flex-wrap gap-2">{checks.map((check) => <label key={check} className="rounded-xl bg-surface px-2.5 py-1.5 text-xs"><input className="mr-1" type="checkbox" checked={selectedChecks.includes(check)} onChange={() => setSelectedChecks((current) => current.includes(check) ? current.filter((item) => item !== check) : [...current, check])} />{check.replaceAll("_", " ")}</label>)}</div>{createMutation.isError ? <p className="mt-2 text-sm text-red-700">{(createMutation.error as Error).message}</p> : null}</Card>
      <div className="grid gap-3 md:grid-cols-2">{(rulesQuery.data ?? []).map((rule) => <Card key={rule.id} className="p-5"><div className="flex items-start justify-between gap-3"><div><h2 className="font-semibold">{rule.name}</h2><p className="mt-1 text-xs text-ink-muted">{rule.schedule} · {rule.mode}</p></div><Badge>{rule.is_active ? "active" : "paused"}</Badge></div><div className="mt-3 flex flex-wrap gap-1">{rule.checks.map((check) => <Badge key={check}>{check}</Badge>)}</div><Button className="mt-4" variant="secondary" disabled={runMutation.isPending} onClick={() => runMutation.mutate(rule.id)}>Run now</Button></Card>)}</div>
      {rulesQuery.isError ? <Card className="p-4 text-sm text-red-700">{(rulesQuery.error as Error).message}</Card> : null}
    </div>
  );
}
