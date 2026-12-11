"use client";

import React from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Upload } from "lucide-react";
import { PlanetaryHeroVisual } from "@/components/brand/PlanetaryHeroVisual";
import { RaihaWordmark } from "@/components/brand/RaihaWordmark";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { useApp } from "@/context/AppContext";

interface HeroSectionProps {
  onOpenUpload: () => void;
}

const ACTION_PROMPTS: Record<
  "Analyze" | "Search" | "Generate" | "Collaborate",
  string
> = {
  Analyze:
    "Analyze our indexed project specifications and summarize architectural risks.",
  Search:
    "Search the knowledge base for Qdrant vector schema and RAG pipeline details.",
  Generate:
    "Generate an executive summary report of our current RAIHA platform capabilities.",
  Collaborate:
    "Draft a sprint alignment update for Veera Chaitanya and the engineering team.",
};

export function HeroSection({ onOpenUpload }: HeroSectionProps) {
  const router = useRouter();
  const { createConversation } = useApp();

  function handleFloatingAction(
    action: "Analyze" | "Search" | "Generate" | "Collaborate"
  ) {
    createConversation(ACTION_PROMPTS[action]);
    router.push("/ai-chat");
  }

  return (
    <Card
      className="relative overflow-hidden p-6 sm:p-7"
      style={{
        backgroundImage:
          "linear-gradient(to bottom right, var(--hero-from), var(--hero-via), var(--hero-to))",
      }}
    >
      <div className="grid grid-cols-1 items-center gap-6 md:grid-cols-12">
        {/* Left copy + CTAs */}
        <div className="md:col-span-6 z-10">
          <RaihaWordmark size="lg" />
          <p className="mt-2 text-sm font-normal tracking-wide text-[var(--text-secondary)]">
            The Arcane Intelligence Core
          </p>

          <p className="mt-5 max-w-[330px] text-[14px] leading-relaxed text-[var(--text-body)]">
            Your AI-powered operating system for enterprise knowledge and automation.
          </p>

          <div className="mt-6 flex flex-wrap items-center gap-3">
            <Button
              variant="primary"
              size="lg"
              onClick={() => router.push("/ai-chat")}
            >
              <span>Start Chatting</span>
              <ArrowRight className="h-4 w-4" />
            </Button>

            <Button variant="secondary" size="lg" onClick={onOpenUpload}>
              <Upload className="h-4 w-4 text-[var(--text-secondary)]" />
              <span>Upload Document</span>
            </Button>
          </div>
        </div>

        {/* Right monochrome planetary visual */}
        <div className="md:col-span-6">
          <PlanetaryHeroVisual onActionSelect={handleFloatingAction} />
        </div>
      </div>
    </Card>
  );
}
