"use client";

import React from "react";
import Link from "next/link";
import { ArrowRight, Layers } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";

interface PhasePreviewPageProps {
  title: string;
  subtitle: string;
  phase: "Phase 2" | "Phase 3";
  plannedModules: string[];
}

export function PhasePreviewPage({
  title,
  subtitle,
  phase,
  plannedModules,
}: PhasePreviewPageProps) {
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-[26px] font-semibold tracking-tight text-[var(--text-primary)]">
            {title}
          </h1>
          <p className="mt-1 text-[13.5px] text-[var(--text-muted)]">{subtitle}</p>
        </div>
        <span className="inline-flex w-fit items-center gap-1.5 rounded-full border border-[var(--border-default)] bg-[var(--bg-card)] px-3 py-1 text-xs font-medium text-[var(--text-body)]">
          Scheduled for {phase}
        </span>
      </div>

      <Card className="p-6">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-2 max-w-xl">
            <div className="inline-flex h-10 w-10 items-center justify-center rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-primary)]">
              <Layers className="h-5 w-5" />
            </div>
            <h2 className="text-base font-semibold text-[var(--text-primary)]">
              {title} Workspace Module
            </h2>
            <p className="text-sm text-[var(--text-muted)] leading-relaxed">
              This route is connected to the RAIHA global navigation shell and ready for{" "}
              {phase} implementation. Phase 1 focuses on Dashboard, Documents, and AI
              Chat.
            </p>
          </div>

          <div className="flex flex-wrap gap-2.5">
            <Link href="/">
              <Button variant="secondary">Return to Dashboard</Button>
            </Link>
            <Link href="/ai-chat">
              <Button variant="primary">
                Open AI Chat
                <ArrowRight className="h-4 w-4" />
              </Button>
            </Link>
          </div>
        </div>

        <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {plannedModules.map((mod) => (
            <div
              key={mod}
              className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-4 py-3 text-xs font-medium text-[var(--text-body)]"
            >
              {mod}
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}
