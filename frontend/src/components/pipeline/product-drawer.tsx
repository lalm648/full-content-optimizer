"use client";

/**
 * Full single-product workspace, opened from any scanned list. Shows every
 * content field (current value + pending draft side by side), images with ALT
 * text, variants, scores, and open issues — with per-field Generate and
 * inline Approve/Reject so one product can be fixed end-to-end in place.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CONTENT_FIELDS, issueInfo } from "@/lib/issue-catalog";
import { scoreTone } from "@/lib/utils";
import { JobProgress } from "@/components/pipeline/job-progress";

type Draft = {
  id: string;
  field_name: string;
  status: string;
  generated_value: string | null;
  edited_value: string | null;
  original_value: string | null;
  confidence: number | null;
  model_name: string | null;
  created_at: string;
};

type ProductDetail = {
  id: string;
  title: string | null;
  handle: string | null;
  vendor: string | null;
  brand: string | null;
  product_type: string | null;
  category: string | null;
  status: string | null;
  content_status: string | null;
  tags: string[];
  body_html: string | null;
  seo_title: string | null;
  seo_description: string | null;
  locked_fields: string[];
  scores: Record<string, number | null>;
  variants: {
    id: string;
    sku: string | null;
    price: string | null;
    option1: string | null;
    option2: string | null;
    option3: string | null;
  }[];
  images: { id: string; src: string; alt_text: string | null; position: number }[];
  issues: { id: string; code: string; severity: string; field: string | null; message: string }[];
  drafts: Draft[];
};

const REVIEWABLE = new Set(["generated_draft", "needs_review"]);

function stripHtml(html: string | null): string {
  if (!html) return "";
  const div = typeof document !== "undefined" ? document.createElement("div") : null;
  if (!div) return html;
  div.innerHTML = html;
  return div.textContent || "";
}

function currentValue(product: ProductDetail, field: string): string {
  switch (field) {
    case "title":
      return product.title ?? "";
    case "description":
      return stripHtml(product.body_html);
    case "seo_title":
      return product.seo_title ?? "";
    case "meta_description":
      return product.seo_description ?? "";
    case "handle":
      return product.handle ?? "";
    case "tags":
      return (product.tags ?? []).join(", ");
    case "product_type":
      return product.product_type ?? "";
    case "category":
      return product.category ?? "";
    case "image_alt_text":
      return product.images.map((i) => i.alt_text).filter(Boolean).join(" · ");
    default:
      return "";
  }
}

export function ProductDrawer({
  productId,
  onClose,
}: {
  productId: string;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [expandedField, setExpandedField] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const detailQuery = useQuery({
    queryKey: ["product-detail", productId],
    queryFn: () => api.get<ProductDetail>(`/api/products/${productId}`),
    refetchInterval: activeJobId ? 3000 : false,
  });

  const generateMutation = useMutation({
    mutationFn: (fields: string[]) =>
      api.post<{ job_id: string }>("/api/generation/single", {
        product_id: productId,
        fields,
      }),
    onSuccess: (data) => setActiveJobId(data.job_id),
  });

  const reviewMutation = useMutation({
    mutationFn: ({ action, id }: { action: "approve" | "reject"; id: string }) =>
      api.post(`/api/drafts/${action}`, { ids: [id] }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["product-detail", productId] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["drafts"] });
    },
  });

  const product = detailQuery.data;
  const draftsByField = new Map<string, Draft>();
  for (const d of product?.drafts ?? []) {
    if (REVIEWABLE.has(d.status) && !draftsByField.has(d.field_name)) {
      draftsByField.set(d.field_name, d);
    }
  }
  const fixableFields = new Set(
    (product?.issues ?? []).flatMap((i) => issueInfo(i.code).fields),
  );

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/40" onClick={onClose}>
      <div
        className="h-full w-full max-w-3xl overflow-y-auto bg-surface-raised shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* ── Header ─────────────────────────────────────────────────── */}
        <div className="sticky top-0 z-10 border-b border-edge bg-surface-raised/95 px-6 py-4 backdrop-blur">
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-center gap-4">
              {product?.images?.[0] ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={product.images[0].src}
                  alt={product.images[0].alt_text ?? ""}
                  className="h-14 w-14 rounded-xl object-cover"
                />
              ) : (
                <div className="flex h-14 w-14 items-center justify-center rounded-xl bg-surface text-xs text-ink-faint">
                  no img
                </div>
              )}
              <div>
                <h2 className="text-lg font-semibold leading-tight">
                  {product?.title || "Untitled product"}
                </h2>
                <p className="mt-0.5 text-xs text-ink-muted">
                  {[product?.vendor, product?.product_type, product?.handle && `/${product.handle}`]
                    .filter(Boolean)
                    .join(" · ") || "—"}
                </p>
              </div>
            </div>
            <Button variant="ghost" onClick={onClose}>
              Close ✕
            </Button>
          </div>

          {product ? (
            <div className="mt-3 flex flex-wrap gap-2">
              {Object.entries(product.scores)
                .filter(([, v]) => v !== null && v !== undefined)
                .map(([k, v]) => (
                  <Badge key={k} tone={scoreTone(v as number)}>
                    {k}: {Math.round(v as number)}
                  </Badge>
                ))}
              {product.content_status ? <Badge>{product.content_status}</Badge> : null}
            </div>
          ) : null}
        </div>

        <div className="space-y-5 px-6 py-5">
          {detailQuery.isLoading ? (
            <p className="text-sm text-ink-muted">Loading product…</p>
          ) : null}
          {detailQuery.isError ? (
            <p className="text-sm text-red-700">{(detailQuery.error as Error).message}</p>
          ) : null}
          {!product ? null : (
            <>
              {/* ── Active generation ────────────────────────────────── */}
              {activeJobId ? (
                <JobProgress jobId={activeJobId} onDismiss={() => setActiveJobId(null)} />
              ) : null}
              {generateMutation.isError ? (
                <p className="text-sm text-red-700">
                  {(generateMutation.error as Error).message}
                </p>
              ) : null}

              {/* ── Open issues ──────────────────────────────────────── */}
              {product.issues.length ? (
                <section className="rounded-2xl border border-edge bg-surface p-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold">
                      {product.issues.length} open issues
                    </h3>
                    {fixableFields.size ? (
                      <Button
                        disabled={generateMutation.isPending}
                        onClick={() => generateMutation.mutate(Array.from(fixableFields))}
                      >
                        {generateMutation.isPending
                          ? "Starting…"
                          : `Fix all AI-fixable (${fixableFields.size} fields)`}
                      </Button>
                    ) : null}
                  </div>
                  <ul className="mt-3 space-y-1.5">
                    {product.issues.map((issue) => (
                      <li key={issue.id} className="flex items-center gap-2 text-sm">
                        <Badge>{issue.severity}</Badge>
                        <span>{issue.message}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : (
                <section className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-800">
                  No open issues on this product.
                </section>
              )}

              {/* ── Content fields ───────────────────────────────────── */}
              <section className="space-y-3">
                <h3 className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
                  Content fields
                </h3>
                {CONTENT_FIELDS.map(({ key, label }) => {
                  const value = currentValue(product, key);
                  const draft = draftsByField.get(key);
                  const draftValue = draft ? draft.edited_value ?? draft.generated_value : null;
                  const locked = product.locked_fields.includes(key);
                  const hasIssue = product.issues.some((i) =>
                    issueInfo(i.code).fields.includes(key),
                  );
                  const expanded = expandedField === key;
                  return (
                    <div
                      key={key}
                      className={`rounded-2xl border p-4 ${
                        hasIssue ? "border-amber-300 bg-amber-50/40" : "border-edge bg-surface"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-medium">{label}</span>
                          {locked ? <Badge tone="gray">locked</Badge> : null}
                          {hasIssue ? <Badge tone="amber">needs work</Badge> : null}
                          {draft ? <Badge tone="blue">draft ready</Badge> : null}
                        </div>
                        <div className="flex gap-1.5">
                          {value.length > 160 || (draftValue ?? "").length > 160 ? (
                            <Button
                              variant="ghost"
                              onClick={() => setExpandedField(expanded ? null : key)}
                            >
                              {expanded ? "Collapse" : "Expand"}
                            </Button>
                          ) : null}
                          {!locked && !draft ? (
                            <Button
                              variant="secondary"
                              disabled={generateMutation.isPending}
                              onClick={() => generateMutation.mutate([key])}
                            >
                              Generate
                            </Button>
                          ) : null}
                        </div>
                      </div>

                      {draft ? (
                        <div className="mt-3 grid gap-3 lg:grid-cols-2">
                          <div className="rounded-xl bg-surface-raised p-3">
                            <p className="text-[10px] uppercase tracking-wide text-ink-faint">
                              Current
                            </p>
                            <p
                              className={`mt-1 whitespace-pre-wrap text-sm ${
                                expanded ? "" : "line-clamp-4"
                              } ${value ? "" : "italic text-ink-faint"}`}
                            >
                              {value || "empty"}
                            </p>
                          </div>
                          <div className="rounded-xl border border-accent/30 bg-accent/5 p-3">
                            <p className="text-[10px] uppercase tracking-wide text-ink-faint">
                              Generated {draft.model_name ? `· ${draft.model_name}` : ""}
                            </p>
                            <p
                              className={`mt-1 whitespace-pre-wrap text-sm ${
                                expanded ? "" : "line-clamp-4"
                              }`}
                            >
                              {draftValue}
                            </p>
                            <div className="mt-2 flex gap-1.5">
                              <Button
                                disabled={reviewMutation.isPending}
                                onClick={() =>
                                  reviewMutation.mutate({ action: "approve", id: draft.id })
                                }
                              >
                                Approve
                              </Button>
                              <Button
                                variant="secondary"
                                disabled={reviewMutation.isPending}
                                onClick={() =>
                                  reviewMutation.mutate({ action: "reject", id: draft.id })
                                }
                              >
                                Reject
                              </Button>
                            </div>
                          </div>
                        </div>
                      ) : (
                        <p
                          className={`mt-2 whitespace-pre-wrap text-sm ${
                            expanded ? "" : "line-clamp-3"
                          } ${value ? "text-ink-muted" : "italic text-ink-faint"}`}
                        >
                          {value || "empty — generate content for this field"}
                        </p>
                      )}
                    </div>
                  );
                })}
              </section>

              {/* ── Images + ALT ─────────────────────────────────────── */}
              {product.images.length ? (
                <section>
                  <h3 className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
                    Images & ALT text
                  </h3>
                  <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
                    {product.images.map((img) => (
                      <figure key={img.id} className="rounded-xl border border-edge bg-surface p-2">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={img.src}
                          alt={img.alt_text ?? ""}
                          className="h-28 w-full rounded-lg object-cover"
                        />
                        <figcaption
                          className={`mt-1.5 line-clamp-2 text-xs ${
                            img.alt_text ? "text-ink-muted" : "italic text-red-600"
                          }`}
                        >
                          {img.alt_text || "missing ALT text"}
                        </figcaption>
                      </figure>
                    ))}
                  </div>
                </section>
              ) : null}

              {/* ── Variants ─────────────────────────────────────────── */}
              {product.variants.length ? (
                <section>
                  <h3 className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
                    Variants ({product.variants.length})
                  </h3>
                  <div className="mt-2 overflow-x-auto rounded-xl border border-edge">
                    <table className="min-w-full text-left text-sm">
                      <thead className="bg-surface text-xs text-ink-muted">
                        <tr>
                          <th className="px-3 py-2">SKU</th>
                          <th className="px-3 py-2">Options</th>
                          <th className="px-3 py-2">Price</th>
                        </tr>
                      </thead>
                      <tbody>
                        {product.variants.slice(0, 12).map((v) => (
                          <tr key={v.id} className="border-t border-edge/60">
                            <td className="px-3 py-2 font-mono text-xs">{v.sku || "—"}</td>
                            <td className="px-3 py-2">
                              {[v.option1, v.option2, v.option3].filter(Boolean).join(" / ") || "—"}
                            </td>
                            <td className="px-3 py-2">{v.price || "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              ) : null}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
