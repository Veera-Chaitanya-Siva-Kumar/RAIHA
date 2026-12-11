import React, { Suspense } from "react";
import { GitHubAnalysisView } from "@/components/github/GitHubAnalysisView";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";

function GitHubAnalysisFallback() {
  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <Skeleton className="h-7 w-48" />
        <Skeleton className="h-4 w-80" />
      </div>
      <Card className="p-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3.5">
            <Skeleton className="h-11 w-11 rounded-full" />
            <div className="space-y-2">
              <Skeleton className="h-4 w-44" />
              <Skeleton className="h-3 w-64" />
            </div>
          </div>
          <Skeleton className="h-10 w-36 rounded-[10px]" />
        </div>
      </Card>
    </div>
  );
}

export default function GitHubAnalysisPage() {
  return (
    <Suspense fallback={<GitHubAnalysisFallback />}>
      <GitHubAnalysisView />
    </Suspense>
  );
}
