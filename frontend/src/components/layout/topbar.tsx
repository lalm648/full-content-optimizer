"use client";

import { usePathname } from "next/navigation";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { routeMap } from "@/lib/routes";

export function Topbar() {
  const pathname = usePathname();
  const { user, logout } = useAuth();

  const pathKey = pathname.replace(/^\//, "") || "dashboard";
  const route = routeMap[pathKey];

  return (
    <header className="sticky top-0 z-10 border-b border-edge/70 bg-surface-raised/85 backdrop-blur">
      <div className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-5 lg:px-6">
        <div>
          <p className="text-xs uppercase tracking-[0.3em] text-ink-faint">
            {route?.eyebrow ?? "Workspace"}
          </p>
          <h2 className="mt-1 text-xl font-semibold">{route?.title ?? "Catalyst"}</h2>
        </div>

        <div className="flex items-center gap-3">
          <div className="rounded-full border border-edge bg-surface px-4 py-2 text-sm">
            <span className="text-ink-muted">{user?.email}</span>
            <span className="ml-2 text-ink-faint">{user?.role}</span>
          </div>
          <Button onClick={() => logout()} variant="secondary">
            Sign out
          </Button>
        </div>
      </div>
    </header>
  );
}
