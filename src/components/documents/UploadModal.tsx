"use client";

import React, { useMemo, useRef, useState } from "react";
import { AlertCircle, FileUp, Upload, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Dropdown } from "@/components/ui/Dropdown";
import { Modal } from "@/components/ui/Modal";
import { useApp } from "@/context/AppContext";
import { ApiError } from "@/lib/api/client";
import { formatFileSize } from "@/utils/format";

interface UploadModalProps {
  open: boolean;
  onClose: () => void;
  defaultProjectId?: string | null;
}

export function UploadModal({
  open,
  onClose,
  defaultProjectId = null,
}: UploadModalProps) {
  const { projects, uploadDocument, addToast } = useApp();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>(
    defaultProjectId ?? "NONE"
  );
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const projectOptions = useMemo(
    () => [
      { label: "Unassigned", value: "NONE" },
      ...projects.map((p) => ({ label: p.name, value: p.id })),
    ],
    [projects]
  );

  function handleFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    setUploadError(null);
    setSelectedFiles((prev) => [...prev, ...Array.from(files)]);
  }

  function removeFile(index: number) {
    setSelectedFiles((prev) => prev.filter((_, i) => i !== index));
  }

  function handleClose() {
    if (isUploading) return;
    setUploadError(null);
    setUploadProgress(0);
    onClose();
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (selectedFiles.length === 0 || isUploading) return;

    setIsUploading(true);
    setUploadError(null);
    setUploadProgress(0);

    const targetProjectId =
      selectedProjectId === "NONE" ? null : selectedProjectId;

    let uploadedCount = 0;
    try {
      for (let idx = 0; idx < selectedFiles.length; idx++) {
        const file = selectedFiles[idx];
        await uploadDocument({
          file,
          projectId: targetProjectId,
          onProgress: (pct) => {
            const overall = Math.round(
              ((idx + pct / 100) / selectedFiles.length) * 100
            );
            setUploadProgress(overall);
          },
        });
        uploadedCount++;
      }

      addToast({
        title:
          uploadedCount === 1
            ? `Uploaded ${selectedFiles[0].name}`
            : `Uploaded ${uploadedCount} documents`,
        description: "Saved in PostgreSQL and isolated backend storage.",
        variant: "success",
        category: "document_status",
      });

      setSelectedFiles([]);
      setUploadProgress(0);
      onClose();
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.message
          : "Document upload failed. Please try again.";
      setUploadError(message);
      addToast({
        title: "Upload failed",
        description: message,
        variant: "error",
      });
    } finally {
      setIsUploading(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={handleClose}
      title="Upload Document"
      subtitle="Upload files to your authenticated RAIHA PostgreSQL workspace (max 25 MB)."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {uploadError && (
          <div className="flex items-start gap-2 rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2.5 text-xs text-[#EF4444]">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{uploadError}</span>
          </div>
        )}

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setIsDragging(false);
            handleFiles(e.dataTransfer.files);
          }}
          onClick={() => !isUploading && fileInputRef.current?.click()}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed px-6 py-8 text-center transition-colors ${
            isDragging
              ? "border-[var(--cosmic-rim-active)] bg-[var(--bg-surface)] shadow-[var(--cosmic-glow-soft)]"
              : "border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/80 hover:border-[var(--cosmic-rim-hover)] hover:bg-[var(--bg-surface)]/60"
          }`}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="hidden"
            onChange={(e) => handleFiles(e.target.files)}
          />
          <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-full border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)] text-[var(--text-strong)]">
            <Upload className="h-5 w-5" />
          </div>
          <p className="text-sm font-medium text-[var(--text-primary)]">
            Drop files here, or <span className="underline">browse</span>
          </p>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            Allowed: PDF, DOCX, DOC, TXT, MD, CSV, XLSX, FIG, JSON, PY, TS, JS
          </p>
        </div>

        {selectedFiles.length > 0 && (
          <div className="space-y-2 max-h-40 overflow-y-auto">
            {selectedFiles.map((file, idx) => (
              <div
                key={`${file.name}-${idx}`}
                className="flex items-center justify-between rounded-lg border border-[var(--border-divider)] bg-[var(--bg-surface)] px-3 py-2 text-xs"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <FileUp className="h-4 w-4 shrink-0 text-[var(--text-body)]" />
                  <span className="truncate font-medium text-[var(--text-primary)]">
                    {file.name}
                  </span>
                  <span className="shrink-0 text-[var(--text-muted)]">
                    ({formatFileSize(file.size)})
                  </span>
                </div>
                {!isUploading && (
                  <button
                    type="button"
                    onClick={() => removeFile(idx)}
                    aria-label={`Remove ${file.name}`}
                    className="rounded p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}

        {isUploading && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px] text-[var(--text-body)]">
              <span>Uploading to RAIHA storage...</span>
              <span>{uploadProgress}%</span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--border-divider)]">
              <div
                className="h-full bg-[var(--text-strong)] transition-all duration-150"
                style={{ width: `${uploadProgress}%` }}
              />
            </div>
          </div>
        )}

        <div>
          <label className="mb-1.5 block text-xs font-medium text-[var(--text-body)]">
            Target Project
          </label>
          <Dropdown
            className="w-full"
            value={selectedProjectId}
            onChange={setSelectedProjectId}
            options={projectOptions}
          />
        </div>

        <div className="flex items-center justify-end gap-2.5 pt-2">
          <Button
            type="button"
            variant="secondary"
            disabled={isUploading}
            onClick={handleClose}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            variant="primary"
            disabled={selectedFiles.length === 0 || isUploading}
          >
            {isUploading
              ? `Uploading (${uploadProgress}%)...`
              : `Upload${selectedFiles.length > 0 ? ` (${selectedFiles.length})` : ""}`}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
