"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

export default function LoginPage() {
  const router = useRouter();
  const { login, status } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [requiresTotp, setRequiresTotp] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login({ email, password, totp_code: requiresTotp ? totpCode : undefined });
      router.replace("/dashboard");
    } catch (err) {
      if (err instanceof ApiError && err.status === 428) {
        setRequiresTotp(true);
        setError("TOTP code required for this account.");
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError("Login failed.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <Card className="w-full max-w-md p-8">
        <div className="mb-8">
          <p className="text-xs uppercase tracking-[0.35em] text-ink-faint">Catalyst</p>
          <h1 className="mt-3 text-4xl font-semibold">Control room access</h1>
          <p className="mt-3 text-sm text-ink-muted">
            Sign in to manage imports, drafting, approvals, Shopify sync, and reporting.
          </p>
        </div>

        <form className="space-y-4" onSubmit={onSubmit}>
          <label className="block">
            <span className="mb-2 block text-sm text-ink-muted">Email</span>
            <input
              className="w-full rounded-2xl border border-edge bg-surface-raised px-4 py-3 outline-none transition focus:border-accent"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="ops@brand.com"
              required
            />
          </label>

          <label className="block">
            <span className="mb-2 block text-sm text-ink-muted">Password</span>
            <input
              className="w-full rounded-2xl border border-edge bg-surface-raised px-4 py-3 outline-none transition focus:border-accent"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>

          {requiresTotp ? (
            <label className="block">
              <span className="mb-2 block text-sm text-ink-muted">TOTP code</span>
              <input
                className="w-full rounded-2xl border border-edge bg-surface-raised px-4 py-3 outline-none transition focus:border-accent"
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value)}
                inputMode="numeric"
                placeholder="123456"
                required
              />
            </label>
          ) : null}

          {error ? (
            <div className="rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              {error}
            </div>
          ) : null}

          <Button className="w-full" disabled={submitting || status === "loading"} type="submit">
            {submitting ? "Signing in..." : "Sign in"}
          </Button>
        </form>
      </Card>
    </main>
  );
}
