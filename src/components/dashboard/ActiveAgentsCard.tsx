"use client";

import React from "react";
import Link from "next/link";
import {
  BarChart2,
  Database,
  MessageSquareText,
  Waypoints,
} from "lucide-react";
import { AgentStatusBadge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { useApp } from "@/context/AppContext";
import type { AgentItem } from "@/types";

function AgentIcon({ iconKey }: { iconKey: AgentItem["iconKey"] }) {
  const cls = "h-4 w-4 text-[#D8DDE2]";
  switch (iconKey) {
    case "triage":
      return <Waypoints className={cls} />;
    case "rag":
      return <MessageSquareText className={cls} />;
    case "analysis":
      return <Database className={cls} />;
    case "report":
      return <BarChart2 className={cls} />;
  }
}

export function ActiveAgentsCard() {
  const { agents } = useApp();

  return (
    <Card className="flex h-full flex-col p-5">
      <div className="mb-4 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <h2 className="text-[15px] font-semibold text-[#F5F5F5]">
            Active Agents
          </h2>
          <span className="rounded border border-[#252A30] bg-[#15191D] px-1.5 py-0.5 text-[10px] font-medium text-[#858D96]">
            Phase 3
          </span>
        </div>
        <Link
          href="/agents"
          className="text-xs font-medium text-[#858D96] transition-colors hover:text-[#F5F5F5]"
        >
          Manage
        </Link>
      </div>

      <div className="flex-1 space-y-3">
        {agents.map((agent) => (
          <div
            key={agent.id}
            className="flex w-full items-center justify-between gap-2.5 rounded-lg px-1 py-1"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[#252A30] bg-[#15191D]">
                <AgentIcon iconKey={agent.iconKey} />
              </div>
              <div className="min-w-0">
                <p className="truncate text-[13px] font-medium text-[#F5F5F5]">
                  {agent.name}
                </p>
                <p className="truncate text-[11px] text-[#858D96]">
                  {agent.description}
                </p>
              </div>
            </div>

            <AgentStatusBadge status="Idle" />
          </div>
        ))}
      </div>
    </Card>
  );
}
