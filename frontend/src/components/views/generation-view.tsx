"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/ui/table";

type ProductRow = {
  id: string;
  title: string;
  vendor: string | null;
  content_score: number | null;
  content_status: string | null;
};

type JobRow = {
  id: string;
  batch_id: string;
  status: string;
  fields: string[];
  product_count: number;
  completed_count: number;
  failed_count: number;
  pending_count: number;
  progress: number;
  estimated_tokens: number;
  created_at: string;
  error_message: string | null;
};

type ModelRow = { id: string; display_name: string; is_active: boolean; is_default: boolean; fallback_priority: number | null };

const fieldOptions = [
  ["title", "Title"],
  ["description", "Description"],
  ["bullet_points", "Bullet points"],
  ["usp", "USPs"],
  ["seo_title", "SEO title"],
  ["meta_description", "Meta description"],
  ["handle", "Handle"],
  ["image_alt_text", "Image alt text"],
  ["tags", "Tags"],
  ["product_type", "Product type"],
  ["category", "Category"],
  ["search_synonyms", "Search synonyms"],
] as const;

export function GenerationView() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [fields, setFields] = useState<string[]>(["description", "seo_title", "meta_description"]);
  const [onlyEmptyFields, setOnlyEmptyFields] = useState(true);

  const productsQuery = useQuery({
    queryKey: ["generation-products", search],
    queryFn: () => api.get<Paged<ProductRow>>("/api/products", search ? { search } : undefined),
  });
  const jobsQuery = useQuery({
    queryKey: ["generation-jobs"],
    queryFn: () => api.get<Paged<JobRow>>("/api/generation/jobs"),
  });
  const modelsQuery = useQuery({
    queryKey: ["generation-models"],
    queryFn: () => api.get<ModelRow[]>("/api/models"),
  });
  const [modelId, setModelId] = useState("");

  const createMutation = useMutation({
    mutationFn: () => {
      if (!selected.size) throw new Error("Select at least one product.");
      if (!fields.length) throw new Error("Select at least one field to generate.");
      return api.post("/api/generation/jobs", {
        selection: { product_ids: Array.from(selected) },
        fields,
        options: {
          language: "en",
          versions: 1,
          only_empty_fields: onlyEmptyFields,
          skip_products_with_pending_drafts: true,
        },
        ai_model_id: modelId || undefined,
      });
    },
    onSuccess: () => {
      setSelected(new Set());
      queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });

  const jobActionMutation = useMutation({
    mutationFn: ({ id, action }: { id: string; action: string }) =>
      api.post(`/api/generation/jobs/${id}/${action}`, action === "retry-failed" ? {} : undefined),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["generation-jobs"] }),
  });

  const products = productsQuery.data?.items ?? [];
  const allVisibleSelected = products.length > 0 && products.every((product) => selected.has(product.id));

  function toggleProduct(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleField(field: string) {
    setFields((current) => (current.includes(field) ? current.filter((item) => item !== field) : [...current, field]));
  }

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">Generation</p>
        <div className="mt-1 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <h1 className="text-2xl font-semibold">Generate product content</h1>
            <p className="mt-1 text-sm text-ink-muted">Select products, choose fields, and dispatch a monitored AI job.</p>
          </div>
          <Badge>{selected.size} selected</Badge>
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-[1.25fr_0.75fr]">
        <Card className="overflow-hidden">
          <div className="flex flex-col gap-3 border-b border-edge/70 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="font-semibold">Choose products</h2>
              <p className="text-xs text-ink-muted">Showing the current catalog page.</p>
            </div>
            <div className="flex gap-2">
              <input
                className="w-48 rounded-xl border border-edge bg-surface px-3 py-2 text-sm"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search products"
              />
              <Button
                variant="secondary"
                onClick={() => setSelected(allVisibleSelected ? new Set() : new Set(products.map((product) => product.id)))}
              >
                {allVisibleSelected ? "Clear page" : "Select page"}
              </Button>
            </div>
          </div>
          <div className="max-h-[26rem] overflow-auto">
            <table className="min-w-full text-left text-sm">
              <thead className="sticky top-0 bg-surface">
                <tr>
                  <th className="w-12 px-5 py-3" />
                  <th className="px-3 py-3 font-medium text-ink-muted">Product</th>
                  <th className="px-3 py-3 font-medium text-ink-muted">Status</th>
                  <th className="px-5 py-3 font-medium text-ink-muted">Score</th>
                </tr>
              </thead>
              <tbody>
                {products.map((product) => (
                  <tr key={product.id} className="border-t border-edge/60">
                    <td className="px-5 py-3">
                      <input type="checkbox" checked={selected.has(product.id)} onChange={() => toggleProduct(product.id)} />
                    </td>
                    <td className="px-3 py-3">
                      <div className="font-medium">{product.title}</div>
                      <div className="text-xs text-ink-muted">{product.vendor || "No vendor"}</div>
                    </td>
                    <td className="px-3 py-3"><Badge>{product.content_status || "imported"}</Badge></td>
                    <td className="px-5 py-3">{product.content_score ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!productsQuery.isLoading && !products.length ? <p className="px-5 py-8 text-sm text-ink-muted">No products match this search.</p> : null}
          </div>
        </Card>

        <Card className="p-5">
          <h2 className="font-semibold">Generation recipe</h2>
          <p className="mt-1 text-xs text-ink-muted">Default chain uses the active model configuration.</p>
          <div className="mt-4 grid grid-cols-2 gap-2">
            {fieldOptions.map(([value, label]) => (
              <label key={value} className="flex items-center gap-2 rounded-xl bg-surface px-3 py-2 text-sm">
                <input type="checkbox" checked={fields.includes(value)} onChange={() => toggleField(value)} />
                {label}
              </label>
            ))}
          </div>
          <label className="mt-4 flex items-center gap-2 text-sm text-ink-muted">
            <input type="checkbox" checked={onlyEmptyFields} onChange={(event) => setOnlyEmptyFields(event.target.checked)} />
            Fill only empty fields
          </label>
          <label className="mt-3 block text-sm">
            <span className="mb-1 block text-xs text-ink-muted">AI model</span>
            <select className="w-full rounded-xl border border-edge bg-surface px-3 py-2" value={modelId} onChange={(event) => setModelId(event.target.value)}>
              <option value="">Default fallback chain</option>
              {(modelsQuery.data ?? []).filter((model) => model.is_active).map((model) => <option key={model.id} value={model.id}>{model.display_name}{model.is_default ? " · default" : ""}</option>)}
            </select>
          </label>
          <Button className="mt-5 w-full" disabled={createMutation.isPending} onClick={() => createMutation.mutate()}>
            {createMutation.isPending ? "Dispatching..." : `Generate ${selected.size || "selected"} products`}
          </Button>
          {createMutation.isError ? <p className="mt-3 text-sm text-red-700">{(createMutation.error as Error).message}</p> : null}
          {createMutation.isSuccess ? <p className="mt-3 text-sm text-green-700">Job queued. Watch progress below.</p> : null}
        </Card>
      </div>

      <DataTable
        title="Generation jobs"
        subtitle="Jobs remain visible while workers process products and failures can be retried."
        columns={[
          { key: "batch_id", label: "Job" },
          { key: "status", label: "Status", type: "status" },
          { key: "product_count", label: "Products", type: "number" },
          { key: "progress", label: "Progress", render: (row) => `${row.progress}%` },
          { key: "failed_count", label: "Failed", type: "number" },
          {
            key: "id",
            label: "Action",
            render: (row) => {
              const action = row.status === "paused" ? "resume" : row.status === "failed" ? "resume" : "cancel";
              return <Button variant="secondary" disabled={jobActionMutation.isPending || ["completed", "cancelled"].includes(row.status)} onClick={() => jobActionMutation.mutate({ id: row.id, action })}>{action}</Button>;
            },
          },
        ]}
        rows={jobsQuery.data?.items ?? []}
      />
      {jobsQuery.isError ? <Card className="p-4 text-sm text-red-700">{(jobsQuery.error as Error).message}</Card> : null}
    </div>
  );
}
