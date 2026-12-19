"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AlertCircle, ArrowRight, Lock, Mail, ShieldCheck, User } from "lucide-react";
import { CosmicBackdrop, CosmicStarFlare } from "@/components/brand/CosmicBackdrop";
import { RaihaWordmark } from "@/components/brand/RaihaWordmark";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { useAuth } from "@/context/AuthContext";
import { ApiError } from "@/lib/api/client";

export default function RegisterPage() {
  const router = useRouter();
  const { register, isAuthenticated, isInitializing } = useAuth();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!isInitializing && isAuthenticated) {
      router.replace("/");
    }
  }, [isAuthenticated, isInitializing, router]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (submitting) return;
    setError(null);

    if (fullName.trim().length < 2) {
      setError("Full name must be at least 2 characters.");
      return;
    }
    if (
      password.length < 8 ||
      !/[a-zA-Z]/.test(password) ||
      !/\d/.test(password)
    ) {
      setError(
        "Password must be at least 8 characters and include a letter and a digit."
      );
      return;
    }

    setSubmitting(true);
    try {
      await register({
        full_name: fullName.trim(),
        email: email.trim(),
        password,
      });
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Unable to create account right now. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="relative flex min-h-screen w-full items-center justify-center overflow-hidden bg-[var(--bg-main)] px-4 py-10">
      <CosmicBackdrop variant="spiral-galaxy" placement="ambient" withFlares={false} />

      <div className="relative z-10 w-full max-w-[432px] space-y-6">
        <div className="flex flex-col items-center text-center">
          <div className="inline-flex items-center gap-2">
            <RaihaWordmark size="sm" />
            <CosmicStarFlare className="h-3.5 w-3.5 text-[var(--cosmic-star-color)] opacity-80" />
          </div>
          <p className="mt-2 text-xs text-[var(--text-muted)]">
            The Arcane Intelligence Core — Enterprise AI Operating System
          </p>
        </div>

        <Card variant="glass" className="relative overflow-hidden p-6 sm:p-7">
          <CosmicBackdrop variant="saturn-rings" placement="corner" withFlares={false} className="opacity-30" />
          <div className="relative z-10">
            <div className="mb-5">
              <div className="inline-flex items-center gap-1.5 text-[10.5px] font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
                <CosmicStarFlare className="h-2.5 w-2.5 text-[var(--cosmic-star-color)]" />
                <span>Workspace Provisioning</span>
              </div>
              <h1 className="mt-1.5 text-xl font-semibold tracking-tight text-[var(--text-strong)]">
                Create your account
              </h1>
              <p className="mt-1 text-xs text-[var(--text-muted)]">
                Provision your personal RAIHA developer workspace.
              </p>
            </div>

            {error && (
              <div
                role="alert"
                className="mb-4 flex items-start gap-2.5 rounded-[10px] border border-[#EF4444]/35 bg-[#EF4444]/10 px-3.5 py-2.5 text-xs text-[#EF4444]"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label
                  htmlFor="reg-name"
                  className="mb-1.5 block text-xs font-medium text-[var(--text-body)]"
                >
                  Full Name
                </label>
                <div className="relative">
                  <User className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    id="reg-name"
                    type="text"
                    required
                    autoComplete="name"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="Veera Chaitanya"
                    className="h-10 w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] pl-10 pr-3.5 text-sm text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <label
                  htmlFor="reg-email"
                  className="mb-1.5 block text-xs font-medium text-[var(--text-body)]"
                >
                  Work Email
                </label>
                <div className="relative">
                  <Mail className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    id="reg-email"
                    type="email"
                    required
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="name@enterprise.com"
                    className="h-10 w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] pl-10 pr-3.5 text-sm text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <label
                  htmlFor="reg-password"
                  className="mb-1.5 block text-xs font-medium text-[var(--text-body)]"
                >
                  Password
                </label>
                <div className="relative">
                  <Lock className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    id="reg-password"
                    type="password"
                    required
                    autoComplete="new-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Min. 8 chars, letters & numbers"
                    className="h-10 w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] pl-10 pr-3.5 text-sm text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>
              </div>

              <Button
                type="submit"
                variant="primary"
                size="lg"
                disabled={submitting}
                className="w-full"
              >
                <span>{submitting ? "Creating account..." : "Create Account"}</span>
                {!submitting && <ArrowRight className="h-4 w-4" />}
              </Button>
            </form>

            <div className="mt-5 flex flex-col gap-3 border-t border-[var(--border-divider)] pt-4 text-center text-xs text-[var(--text-muted)]">
              <p>
                Already have an account?{" "}
                <Link
                  href="/login"
                  className="font-medium text-[var(--text-strong)] hover:underline"
                >
                  Sign in
                </Link>
              </p>
              <p className="inline-flex items-center justify-center gap-1.5 text-[10.5px] text-[var(--text-muted)]">
                <ShieldCheck className="h-3 w-3" />
                <span>Argon2id + HttpOnly JWT Session Protection</span>
              </p>
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
}
