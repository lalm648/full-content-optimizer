import { notFound } from "next/navigation";
import { DashboardView } from "@/components/views/dashboard-view";
import { AuditsView } from "@/components/views/audits-view";
import { DraftsView } from "@/components/views/drafts-view";
import { ExportsView } from "@/components/views/exports-view";
import { GenerationView } from "@/components/views/generation-view";
import { ImportsView } from "@/components/views/imports-view";
import { ProductsView } from "@/components/views/products-view";
import { ResourceView } from "@/components/views/resource-view";
import { StoresView } from "@/components/views/stores-view";
import { QualityActionsView } from "@/components/views/quality-actions-view";
import { ShopifyPushView } from "@/components/views/shopify-push-view";
import { SmartWorkerView } from "@/components/views/smart-worker-view";
import { ProvidersView } from "@/components/views/providers-view";
import { routeMap } from "@/lib/routes";

export default function RoutedPage({
  params,
}: {
  params: { slug: string[] };
}) {
  const path = params.slug.join("/");
  const route = routeMap[path];

  if (!route) {
    notFound();
  }

  if (route.kind === "dashboard") {
    return <DashboardView />;
  }

  if (path === "imports") {
    return <ImportsView />;
  }

  if (path === "products") {
    return <ProductsView />;
  }

  if (path === "generation/jobs") {
    return <GenerationView />;
  }

  if (path === "drafts") {
    return <DraftsView />;
  }

  if (path === "drafts/approved") {
    return <DraftsView approved />;
  }

  if (path === "audits/summary") {
    return <AuditsView />;
  }

  if (path === "audits/issues") {
    return <AuditsView issuesOnly />;
  }

  if (path === "exports") {
    return <ExportsView />;
  }

  if (path === "stores") {
    return <StoresView />;
  }

  if (path === "duplicates") {
    return <QualityActionsView />;
  }

  if (path === "handles/issues") {
    return <QualityActionsView handles />;
  }

  if (path === "shopify/push-jobs") {
    return <ShopifyPushView />;
  }

  if (path === "smart-worker/rules") {
    return <SmartWorkerView />;
  }

  if (path === "models/providers") {
    return <ProvidersView />;
  }

  return <ResourceView route={route} />;
}
