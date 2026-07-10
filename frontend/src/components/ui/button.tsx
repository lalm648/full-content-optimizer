import * as React from "react";
import { cn } from "@/lib/utils";

type Props = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost";
};

export function Button({ className, variant = "primary", ...props }: Props) {
  return (
    <button
      className={cn(
        "rounded-2xl px-4 py-2.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-60",
        variant === "primary" && "bg-accent text-white hover:bg-[#9c5428]",
        variant === "secondary" &&
          "border border-edge bg-surface-raised text-ink hover:bg-surface",
        variant === "ghost" && "text-ink-muted hover:bg-surface hover:text-ink",
        className,
      )}
      {...props}
    />
  );
}
