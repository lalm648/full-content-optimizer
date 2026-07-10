"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/ui/table";

type ImportRow = { id: string; filename: string; created_at: string };
type ExportRow = {
  id: string;
  export_kind: string;
  status: string;
  filename: string | null;
  row_count: number | null;
  product_count: number | null;
  changed_field_count: number | null;
  error_message: string | null;
  created_at: string;
  completed_at: string | null;
};

export function ExportsView() {
  const queryClient = useQueryClient();
  const [importFileId, setImportFileId] = useState("");
  const importsQuery = useQuery({
    queryKey: ["export-imports"],
    queryFn: () => api.get<Paged<ImportRow>>("/api/imports"),
  });
  const exportsQuery = useQuery({
    queryKey: ["exports"],
    queryFn: () => api.get<Paged<ExportRow>>("/api/exports"),
  });
  const createMutation = useMutation({
    mutationFn: () => {
      if (!importFileId) throw new Error("Choose the source import file first.");
      return api.post("/api/exports", { import_file_id: importFileId });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["exports"] }),
  });

  async function download(id: string, filename?: string | null) {
    const response = await api.download(`/api/exports/${id}/download`);
    if (!response.ok) throw new Error(`Download failed (${response.status}).`);
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename || "catalyst-export.csv";
    anchor.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <p className="text-[10px] uppercase tracking-[0.3em] text-ink-faint">Delivery</p>
        <div className="mt-1 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div><h1 className="text-2xl font-semibold">Exports</h1><p className="mt-1 text-sm text-ink-muted">Replay the imported CSV with approved content applied, then download the validated artifact.</p></div>
          <div className="flex gap-2">
            <select className="rounded-xl border border-edge bg-surface px-3 py-2 text-sm" value={importFileId} onChange={(event) => setImportFileId(event.target.value)}>
              <option value="">Select source file</option>
              {(importsQuery.data?.items ?? []).map((file) => <option key={file.id} value={file.id}>{file.filename}</option>)}
            </select>
            <Button disabled={createMutation.isPending} onClick={() => createMutation.mutate()}>{createMutation.isPending ? "Queueing..." : "Create export"}</Button>
          </div>
        </div>
        {createMutation.isError ? <p className="mt-3 text-sm text-red-700">{(createMutation.error as Error).message}</p> : null}
      </Card>
      <DataTable
        title="Export jobs"
        subtitle="Download becomes available when the worker validates the output."
        columns={[
          { key: "filename", label: "File" },
          { key: "status", label: "Status", type: "status" },
          { key: "row_count", label: "Rows", type: "number" },
          { key: "changed_field_count", label: "Changed fields", type: "number" },
          { key: "created_at", label: "Created", type: "date" },
          { key: "id", label: "Action", render: (row) => <Button variant="secondary" disabled={!['ready', 'ready_with_warnings', 'blocked'].includes(row.status)} onClick={() => download(row.id, row.filename)}>Download</Button> },
        ]}
        rows={exportsQuery.data?.items ?? []}
      />
      {exportsQuery.isError ? <Card className="p-4 text-sm text-red-700">{(exportsQuery.error as Error).message}</Card> : null}
    </div>
  );
}
