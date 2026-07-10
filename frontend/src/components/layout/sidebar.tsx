"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { navigationSections } from "@/lib/routes";
import { cn } from "@/lib/utils";

export function Sidebar() {
  const pathname = usePathname();
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({
    "Operate:Workspace": true,
    "Operate:Generation & review": true,
    "Configure:Connections": true,
  });

  return (
    <aside className="border-b border-edge/70 bg-surface-raised/80 px-3 py-3 backdrop-blur lg:min-h-screen lg:border-b-0 lg:border-r lg:px-3">
      <div className="mb-4 flex items-end justify-between lg:block">
        <div>
          <p className="text-[10px] uppercase tracking-[0.35em] text-ink-faint">Catalyst</p>
          <h1 className="mt-1 text-xl font-semibold">Ops Console</h1>
        </div>
      </div>

      <nav className="grid gap-3 lg:sticky lg:top-3">
        {navigationSections.map((section) => (
          <div key={section.title}>
            <p className="mb-1.5 px-2 text-[10px] uppercase tracking-[0.28em] text-ink-faint">
              {section.title}
            </p>
            <div className="grid gap-0.5">
              {section.groups.map((group) => {
                const groupKey = `${section.title}:${group.label}`;
                const groupActive = group.items.some((item) =>
                  pathname === item.href || (pathname.startsWith(item.href) && item.href !== "/dashboard"),
                );
                const isOpen = openGroups[groupKey] ?? groupActive;
                return (
                  <div key={groupKey}>
                    <button
                      type="button"
                      className="flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left text-[11px] font-medium text-ink-muted hover:bg-surface"
                      aria-expanded={isOpen}
                      onClick={() => setOpenGroups((current) => ({ ...current, [groupKey]: !isOpen }))}
                    >
                      <span>{group.label}</span>
                      <span className={cn("text-xs transition-transform", isOpen && "rotate-180")}>⌄</span>
                    </button>
                    {isOpen ? (
                      <div className="grid gap-0.5 pb-1">
                        {group.items.map((item) => {
                          const active =
                            pathname === item.href || (pathname.startsWith(item.href) && item.href !== "/dashboard");
                          return (
                            <Link
                              key={item.href}
                              className={cn(
                                "rounded-lg px-2.5 py-1.5 text-[13px] transition",
                                active
                                  ? "bg-accent text-white shadow-[0_10px_24px_rgba(120,64,24,0.2)]"
                                  : "text-ink-muted hover:bg-surface hover:text-ink",
                              )}
                              href={item.href}
                            >
                              {item.label}
                            </Link>
                          );
                        })}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </nav>
    </aside>
  );
}
