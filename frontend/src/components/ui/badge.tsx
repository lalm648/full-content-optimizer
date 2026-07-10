import { cn, statusTone } from "@/lib/utils";

const toneClasses = {
  green: "bg-emerald-100 text-emerald-800",
  amber: "bg-amber-100 text-amber-800",
  red: "bg-red-100 text-red-800",
  blue: "bg-sky-100 text-sky-800",
  gray: "bg-stone-200 text-stone-700",
  violet: "bg-violet-100 text-violet-800",
};

export function Badge({
  children,
  tone,
}: {
  children: React.ReactNode;
  tone?: keyof typeof toneClasses;
}) {
  const resolvedTone =
    tone ?? (typeof children === "string" ? statusTone(children) : "gray");
  return (
    <span
      className={cn(
        "inline-flex rounded-full px-2.5 py-1 text-xs font-medium capitalize",
        toneClasses[resolvedTone],
      )}
    >
      {children}
    </span>
  );
}
