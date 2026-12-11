import React from "react";
import { FileSearch } from "lucide-react";

interface EmptyStateProps {
  title: string;
  description: string;
  action?: React.ReactNode;
  icon?: React.ReactNode;
}

export function EmptyState({ title, description, action, icon }: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-[#252A30] bg-[#0B0D10] px-6 py-14 text-center">
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-full border border-[#252A30] bg-[#15191D] text-[#B7BDC4]">
        {icon ?? <FileSearch className="h-5 w-5" />}
      </div>
      <h3 className="text-sm font-semibold text-[#F5F5F5]">{title}</h3>
      <p className="mt-1 max-w-sm text-xs text-[#858D96]">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
