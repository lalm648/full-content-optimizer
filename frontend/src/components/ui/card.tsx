import { cn } from "@/lib/utils";

export function Card({
  className,
  children,
}: {
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <section
      className={cn(
        "rounded-[22px] border border-edge/80 bg-surface-raised/90 shadow-[0_12px_38px_rgba(68,50,35,0.07)]",
        className,
      )}
    >
      {children}
    </section>
  );
}
