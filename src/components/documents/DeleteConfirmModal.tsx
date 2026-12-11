"use client";

import React, { useState } from "react";
import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import type { DocumentItem } from "@/types";

interface DeleteConfirmModalProps {
  document: DocumentItem | null;
  onClose: () => void;
  onConfirm: (doc: DocumentItem) => Promise<void>;
}

export function DeleteConfirmModal({
  document,
  onClose,
  onConfirm,
}: DeleteConfirmModalProps) {
  const [deleting, setDeleting] = useState(false);

  if (!document) return null;

  async function handleConfirm() {
    if (!document || deleting) return;
    setDeleting(true);
    try {
      await onConfirm(document);
      onClose();
    } finally {
      setDeleting(false);
    }
  }

  return (
    <Modal
      open={Boolean(document)}
      onClose={() => !deleting && onClose()}
      title="Delete Document"
      subtitle="This action permanently deletes the file and its PostgreSQL metadata."
      maxWidthClass="max-w-md"
    >
      <div className="space-y-4">
        <div className="flex items-start gap-3 rounded-xl border border-[#EF4444]/30 bg-[#EF4444]/10 p-3.5">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#EF4444]" />
          <div className="text-xs leading-relaxed text-[var(--text-primary)]">
            Are you sure you want to delete{" "}
            <span className="font-semibold">{document.name}</span> (
            {document.sizeLabel})?
          </div>
        </div>

        <div className="flex items-center justify-end gap-2.5">
          <Button
            variant="secondary"
            disabled={deleting}
            onClick={onClose}
          >
            Cancel
          </Button>
          <Button
            variant="danger"
            disabled={deleting}
            onClick={() => void handleConfirm()}
          >
            {deleting ? "Deleting..." : "Delete Document"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
