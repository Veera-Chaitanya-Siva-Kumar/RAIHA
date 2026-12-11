"use client";

import React from "react";
import { AlertTriangle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";

interface GitHubDisconnectModalProps {
  open: boolean;
  githubUsername: string | null;
  isDisconnecting: boolean;
  onClose: () => void;
  onConfirm: () => Promise<void> | void;
}

export function GitHubDisconnectModal({
  open,
  githubUsername,
  isDisconnecting,
  onClose,
  onConfirm,
}: GitHubDisconnectModalProps) {
  return (
    <Modal
      open={open}
      onClose={isDisconnecting ? () => undefined : onClose}
      title="Disconnect GitHub Account"
      subtitle="Revoke RAIHA access and purge stored encrypted credentials"
      maxWidthClass="max-w-md"
    >
      <div className="space-y-4">
        <div className="flex items-start gap-3 rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3.5">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#F59E0B]" />
          <div className="space-y-1 text-xs leading-relaxed text-[var(--text-body)]">
            <p className="font-medium text-[var(--text-primary)]">
              {githubUsername
                ? `Disconnect @${githubUsername} from RAIHA?`
                : "Disconnect your GitHub App authorization?"}
            </p>
            <p className="text-[var(--text-muted)]">
              RAIHA will attempt to revoke your GitHub user token upstream, permanently
              delete encrypted access and refresh tokens from PostgreSQL, and mark
              saved repositories as inactive until you reconnect.
            </p>
          </div>
        </div>

        <div className="flex items-center justify-end gap-2.5 pt-1">
          <Button
            type="button"
            variant="secondary"
            size="md"
            onClick={onClose}
            disabled={isDisconnecting}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            size="md"
            onClick={() => void onConfirm()}
            disabled={isDisconnecting}
            data-testid="confirm-disconnect-github-btn"
          >
            {isDisconnecting ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Disconnecting...
              </>
            ) : (
              "Disconnect GitHub"
            )}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
