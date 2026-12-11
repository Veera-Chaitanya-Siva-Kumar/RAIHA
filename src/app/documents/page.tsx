import React, { Suspense } from "react";
import { DocumentsView } from "@/components/documents/DocumentsView";
import { Skeleton } from "@/components/ui/Skeleton";

export default function DocumentsPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4">
          <Skeleton className="h-12 w-64" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-96 w-full" />
        </div>
      }
    >
      <DocumentsView />
    </Suspense>
  );
}
