"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FileCode2,
  FileText,
  Folder,
  FolderGit2,
  FolderOpen,
  GitBranch,
  Loader2,
  Lock,
  RefreshCw,
  RotateCw,
  Search,
  ShieldAlert,
  X,
  XCircle,
} from "lucide-react";
import { GitHubFileDetailViewer } from "@/components/github/GitHubFileDetailViewer";
import { TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Dropdown, type DropdownOption } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  fetchGitHubRepositoryFileContent,
  fetchGitHubRepositoryFileDetail,
  fetchGitHubRepositoryFiles,
  fetchGitHubRepositoryTree,
  type GitHubFileSortBy,
} from "@/lib/api/github";
import type {
  ApiGitHubRepository,
  ApiGitHubRepositoryFileContentResponse,
  ApiGitHubRepositoryFileDetailResponse,
  ApiGitHubRepositoryFileItem,
  ApiGitHubRepositorySyncStatusResponse,
  ApiGitHubTreeDirectoryItem,
  ApiGitHubTreeFileItem,
} from "@/lib/api/types";
import {
  formatGitHubSyncStatusDisplay,
  getBreadcrumbSegments,
  getFileBaseName,
  isLikelyContentReadableFile,
  parseGitHubFileApiError,
  type ParsedGitHubFileError,
} from "@/lib/github/githubHelpers";
import { formatFileSize } from "@/utils/format";

interface GitHubRepositoryFileExplorerProps {
  repository: ApiGitHubRepository;
  syncStatusDetail?: ApiGitHubRepositorySyncStatusResponse | null;
  isSyncTriggering?: boolean;
  isSyncCancelling?: boolean;
  externalRefreshToken?: number;
  onTriggerSync?: () => void;
  onCancelSync?: () => void;
  onClose?: () => void;
}

interface TreeCacheNode {
  directories: ApiGitHubTreeDirectoryItem[];
  files: ApiGitHubTreeFileItem[];
}

interface SnapshotBannerMeta {
  hasSourceSnapshot: boolean;
  syncId: string | null;
  commitSha: string | null;
  branch: string | null;
  syncScope: string | null;
  classifierVersion: string | null;
}

const PAGE_LIMIT = 25;

const CATEGORY_OPTIONS: DropdownOption[] = [
  { label: "All Categories", value: "" },
  { label: "Source", value: "source" },
  { label: "Test", value: "test" },
  { label: "Config", value: "config" },
  { label: "Infrastructure", value: "infrastructure" },
  { label: "Documentation", value: "documentation" },
  { label: "Build", value: "build" },
  { label: "Manifest", value: "manifest" },
  { label: "Other", value: "other" },
];

const SORT_OPTIONS: DropdownOption[] = [
  { label: "Path (A–Z)", value: "path:asc" },
  { label: "Path (Z–A)", value: "path:desc" },
  { label: "Original Size (Largest)", value: "size_bytes:desc" },
  { label: "Sanitized Size (Largest)", value: "sanitized_size_bytes:desc" },
  { label: "Language (A–Z)", value: "language:asc" },
  { label: "Category (A–Z)", value: "category:asc" },
];

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}

export function GitHubRepositoryFileExplorer({
  repository,
  syncStatusDetail = null,
  isSyncTriggering = false,
  isSyncCancelling = false,
  externalRefreshToken = 0,
  onTriggerSync,
  onCancelSync,
  onClose,
}: GitHubRepositoryFileExplorerProps) {
  const [reloadNonce, setReloadNonce] = useState(0);
  const [pinnedSyncId, setPinnedSyncId] = useState<string | null>(null);
  const [snapshotMeta, setSnapshotMeta] = useState<SnapshotBannerMeta>({
    hasSourceSnapshot: true,
    syncId: null,
    commitSha: null,
    branch: null,
    syncScope: null,
    classifierVersion: null,
  });
  const [snapshotConflict, setSnapshotConflict] = useState<ParsedGitHubFileError | null>(
    null
  );

  // Tree state
  const [activeDirPath, setActiveDirPath] = useState("");
  const [expandedDirs, setExpandedDirs] = useState<Set<string>>(() => new Set([""]));
  const [treeCache, setTreeCache] = useState<Record<string, TreeCacheNode>>({});
  const [loadingTreeDirs, setLoadingTreeDirs] = useState<Set<string>>(() => new Set());
  const [treeError, setTreeError] = useState<ParsedGitHubFileError | null>(null);
  const [mobilePanel, setMobilePanel] = useState<"tree" | "files" | "preview">("tree");

  // File inventory filters & pagination
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [languageFilter, setLanguageFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState<"all" | "tests" | "exclude_generated">(
    "all"
  );
  const [sortValue, setSortValue] = useState("path:asc");
  const [offset, setOffset] = useState(0);

  const [files, setFiles] = useState<ApiGitHubRepositoryFileItem[]>([]);
  const [totalFiles, setTotalFiles] = useState(0);
  const [observedLanguages, setObservedLanguages] = useState<string[]>([]);
  const [filesLoading, setFilesLoading] = useState(true);
  const [filesError, setFilesError] = useState<ParsedGitHubFileError | null>(null);

  // Selected file detail & content
  const [selectedFileSummary, setSelectedFileSummary] = useState<{
    id: string;
    path: string;
  } | null>(null);
  const [detail, setDetail] = useState<ApiGitHubRepositoryFileDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<ParsedGitHubFileError | null>(null);
  const [content, setContent] = useState<ApiGitHubRepositoryFileContentResponse | null>(
    null
  );
  const [contentLoading, setContentLoading] = useState(false);
  const [contentError, setContentError] = useState<ParsedGitHubFileError | null>(null);

  // Concurrency guards & caches
  const mountedRepoIdRef = useRef(repository.id);
  const pinnedSyncIdRef = useRef<string | null>(null);
  const prevExternalRefreshTokenRef = useRef(externalRefreshToken);
  const filesSeqRef = useRef(0);
  const selectionSeqRef = useRef(0);
  const selectionAbortRef = useRef<AbortController | null>(null);
  const treeAbortRef = useRef<Record<string, AbortController>>({});
  const detailCacheRef = useRef<Map<string, ApiGitHubRepositoryFileDetailResponse>>(
    new Map()
  );
  const contentCacheRef = useRef<Map<string, ApiGitHubRepositoryFileContentResponse>>(
    new Map()
  );

  useEffect(() => {
    mountedRepoIdRef.current = repository.id;
    const activeTreeControllers = treeAbortRef.current;
    return () => {
      selectionAbortRef.current?.abort();
      for (const ctrl of Object.values(activeTreeControllers)) {
        ctrl.abort();
      }
    };
  }, [repository.id]);

  // Debounce filename/path search cleanly
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const handleReloadSnapshot = useCallback(() => {
    selectionAbortRef.current?.abort();
    selectionSeqRef.current += 1;
    for (const ctrl of Object.values(treeAbortRef.current)) {
      ctrl.abort();
    }
    treeAbortRef.current = {};
    detailCacheRef.current.clear();
    contentCacheRef.current.clear();

    setSnapshotConflict(null);
    pinnedSyncIdRef.current = null;
    setPinnedSyncId(null);
    setActiveDirPath("");
    setExpandedDirs(new Set([""]));
    setTreeCache({});
    setLoadingTreeDirs(new Set());
    setTreeError(null);
    setOffset(0);
    setSelectedFileSummary(null);
    setDetail(null);
    setDetailError(null);
    setContent(null);
    setContentError(null);
    setObservedLanguages([]);
    setReloadNonce((n) => n + 1);
  }, []);

  useEffect(() => {
    if (externalRefreshToken > prevExternalRefreshTokenRef.current) {
      prevExternalRefreshTokenRef.current = externalRefreshToken;
      void Promise.resolve().then(() => {
        handleReloadSnapshot();
      });
    }
  }, [externalRefreshToken, handleReloadSnapshot]);

  // Load paginated & filtered file inventory + anchor snapshot & root tree
  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    const mySeq = ++filesSeqRef.current;
    const [rawSortBy, rawSortOrder] = sortValue.split(":");
    const sortBy = (rawSortBy || "path") as GitHubFileSortBy;
    const sortOrder = rawSortOrder === "desc" ? "desc" : "asc";

    void Promise.resolve()
      .then(() => {
        if (cancelled) return null;
        setFilesLoading(true);
        setFilesError(null);
        return fetchGitHubRepositoryFiles(
          repository.id,
          {
            sync_id: pinnedSyncIdRef.current,
            dir_path: activeDirPath || null,
            search: debouncedSearch || null,
            language: languageFilter || null,
            category: categoryFilter || null,
            is_test: roleFilter === "tests" ? true : null,
            is_generated: roleFilter === "exclude_generated" ? false : null,
            sort_by: sortBy,
            sort_order: sortOrder,
            limit: PAGE_LIMIT,
            offset,
          },
          { signal: controller.signal }
        );
      })
      .then((res) => {
        if (!res || cancelled || filesSeqRef.current !== mySeq) return;

        setFiles(res.items);
        setTotalFiles(res.total);
        setSnapshotMeta({
          hasSourceSnapshot: res.has_source_snapshot,
          syncId: res.sync_id,
          commitSha: res.commit_sha,
          branch: res.branch,
          syncScope: res.sync_scope,
          classifierVersion: res.classifier_version,
        });

        setObservedLanguages((prev) => {
          const next = new Set(prev);
          let changed = false;
          for (const item of res.items) {
            const lang = item.classification?.language;
            if (lang && !next.has(lang)) {
              next.add(lang);
              changed = true;
            }
          }
          return changed ? Array.from(next).sort((a, b) => a.localeCompare(b)) : prev;
        });

        if (res.has_source_snapshot && res.sync_id && pinnedSyncIdRef.current !== res.sync_id) {
          pinnedSyncIdRef.current = res.sync_id;
          setPinnedSyncId(res.sync_id);
        }
      })
      .catch((err) => {
        if (cancelled || filesSeqRef.current !== mySeq || isAbortError(err)) return;
        const parsed = parseGitHubFileApiError(err);
        if (parsed.kind === "snapshot_changed") {
          setSnapshotConflict(parsed);
        } else {
          setFilesError(parsed);
        }
      })
      .finally(() => {
        if (!cancelled && filesSeqRef.current === mySeq) {
          setFilesLoading(false);
        }
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [
    repository.id,
    activeDirPath,
    debouncedSearch,
    languageFilter,
    categoryFilter,
    roleFilter,
    sortValue,
    offset,
    reloadNonce,
  ]);

  // Load root directory tree pinned to active sync once snapshot exists
  useEffect(() => {
    if (!snapshotMeta.hasSourceSnapshot) return;
    const effectiveSync = pinnedSyncId || snapshotMeta.syncId;
    if (!effectiveSync || treeCache[""] !== undefined) return;

    let cancelled = false;
    const controller = new AbortController();

    void Promise.resolve()
      .then(() => {
        if (cancelled) return null;
        setTreeError(null);
        setLoadingTreeDirs((prev) => {
          const next = new Set(prev);
          next.add("");
          return next;
        });
        return fetchGitHubRepositoryTree(
          repository.id,
          { sync_id: effectiveSync, dir_path: null },
          { signal: controller.signal }
        );
      })
      .then((treeRes) => {
        if (!treeRes || cancelled) return;
        if (!treeRes.has_source_snapshot) return;
        setTreeCache((prev) => ({
          ...prev,
          "": {
            directories: treeRes.directories,
            files: treeRes.files,
          },
        }));
      })
      .catch((err) => {
        if (cancelled || isAbortError(err)) return;
        const parsed = parseGitHubFileApiError(err);
        if (parsed.kind === "snapshot_changed") {
          setSnapshotConflict(parsed);
        } else {
          setTreeError(parsed);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingTreeDirs((prev) => {
            const next = new Set(prev);
            next.delete("");
            return next;
          });
        }
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [
    repository.id,
    pinnedSyncId,
    snapshotMeta.hasSourceSnapshot,
    snapshotMeta.syncId,
    treeCache,
    reloadNonce,
  ]);

  const loadDirectoryNode = useCallback(
    (dirPath: string) => {
      if (treeCache[dirPath] !== undefined) return;
      const effectiveSync = pinnedSyncId || snapshotMeta.syncId;
      if (!effectiveSync) return;

      treeAbortRef.current[dirPath]?.abort();
      const controller = new AbortController();
      treeAbortRef.current[dirPath] = controller;

      setTreeError(null);
      setLoadingTreeDirs((prev) => {
        const next = new Set(prev);
        next.add(dirPath);
        return next;
      });

      fetchGitHubRepositoryTree(
        repository.id,
        { sync_id: effectiveSync, dir_path: dirPath || null },
        { signal: controller.signal }
      )
        .then((treeRes) => {
          if (controller.signal.aborted || mountedRepoIdRef.current !== repository.id) {
            return;
          }
          setTreeCache((prev) => ({
            ...prev,
            [dirPath]: {
              directories: treeRes.directories,
              files: treeRes.files,
            },
          }));
        })
        .catch((err) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          const parsed = parseGitHubFileApiError(err);
          if (parsed.kind === "snapshot_changed") {
            setSnapshotConflict(parsed);
          } else {
            setTreeError(parsed);
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            setLoadingTreeDirs((prev) => {
              const next = new Set(prev);
              next.delete(dirPath);
              return next;
            });
          }
        });
    },
    [repository.id, pinnedSyncId, snapshotMeta.syncId, treeCache]
  );

  const handleToggleExpandDir = useCallback(
    (dirPath: string) => {
      setExpandedDirs((prev) => {
        const next = new Set(prev);
        if (next.has(dirPath)) {
          next.delete(dirPath);
        } else {
          next.add(dirPath);
          loadDirectoryNode(dirPath);
        }
        return next;
      });
    },
    [loadDirectoryNode]
  );

  const handleSelectDirectory = useCallback(
    (dirPath: string) => {
      setActiveDirPath(dirPath);
      setOffset(0);
      if (dirPath && !expandedDirs.has(dirPath)) {
        setExpandedDirs((prev) => {
          const next = new Set(prev);
          next.add(dirPath);
          return next;
        });
        loadDirectoryNode(dirPath);
      }
      if (typeof window !== "undefined" && window.innerWidth < 1024) {
        setMobilePanel("files");
      }
    },
    [expandedDirs, loadDirectoryNode]
  );

  const loadSelectedFile = useCallback(
    (
      target: { id: string; path: string; readableHint?: boolean },
      options?: { bypassCache?: boolean }
    ) => {
      const effectiveSync = pinnedSyncId || snapshotMeta.syncId || "active";
      const cacheKey = `${effectiveSync}:${target.id}`;

      selectionAbortRef.current?.abort();
      const controller = new AbortController();
      selectionAbortRef.current = controller;
      const mySeq = ++selectionSeqRef.current;

      setSelectedFileSummary({ id: target.id, path: target.path });
      setDetailError(null);
      setContentError(null);

      const cachedDetail = !options?.bypassCache
        ? detailCacheRef.current.get(cacheKey) ?? null
        : null;
      const cachedContent = !options?.bypassCache
        ? contentCacheRef.current.get(cacheKey) ?? null
        : null;

      if (cachedDetail && (cachedContent || !cachedDetail.has_sanitized_content)) {
        setDetail(cachedDetail);
        setContent(cachedContent);
        setDetailLoading(false);
        setContentLoading(false);
        return;
      }

      const shouldFetchContent = target.readableHint !== false;
      setDetail(cachedDetail);
      setContent(cachedContent);
      setDetailLoading(!cachedDetail);
      setContentLoading(shouldFetchContent && !cachedContent);

      const syncParam = pinnedSyncId || snapshotMeta.syncId || null;

      const detailPromise = cachedDetail
        ? Promise.resolve(cachedDetail)
        : fetchGitHubRepositoryFileDetail(
            repository.id,
            target.id,
            { sync_id: syncParam },
            { signal: controller.signal }
          );

      const contentPromise =
        !shouldFetchContent || cachedContent
          ? Promise.resolve(cachedContent)
          : fetchGitHubRepositoryFileContent(
              repository.id,
              target.id,
              { sync_id: syncParam },
              { signal: controller.signal }
            );

      void Promise.allSettled([detailPromise, contentPromise]).then(
        ([detailSettled, contentSettled]) => {
          if (controller.signal.aborted || selectionSeqRef.current !== mySeq) return;

          if (detailSettled.status === "fulfilled") {
            const det = detailSettled.value;
            detailCacheRef.current.set(cacheKey, det);
            setDetail(det);
            setDetailError(null);
          } else if (!isAbortError(detailSettled.reason)) {
            const parsed = parseGitHubFileApiError(detailSettled.reason);
            if (parsed.kind === "snapshot_changed") {
              setSnapshotConflict(parsed);
            }
            setDetailError(parsed);
          }
          setDetailLoading(false);

          if (contentSettled.status === "fulfilled") {
            const cnt = contentSettled.value;
            if (cnt) {
              contentCacheRef.current.set(cacheKey, cnt);
            }
            setContent(cnt);
            setContentError(null);
          } else if (!isAbortError(contentSettled.reason)) {
            const parsed = parseGitHubFileApiError(contentSettled.reason);
            if (parsed.kind === "snapshot_changed") {
              setSnapshotConflict(parsed);
            }
            setContent(null);
            setContentError(parsed);
          }
          setContentLoading(false);
        }
      );
    },
    [repository.id, pinnedSyncId, snapshotMeta.syncId]
  );

  const handleSelectFile = useCallback(
    (target: { id: string; path: string; readableHint?: boolean }) => {
      loadSelectedFile(target);
      setMobilePanel("preview");
    },
    [loadSelectedFile]
  );

  const languageOptions = useMemo<DropdownOption[]>(() => {
    const opts: DropdownOption[] = [{ label: "All Languages", value: "" }];
    for (const lang of observedLanguages) {
      opts.push({ label: lang, value: lang });
    }
    return opts;
  }, [observedLanguages]);

  const breadcrumbs = useMemo(
    () => getBreadcrumbSegments(activeDirPath),
    [activeDirPath]
  );

  function renderTreeBranch(dirPath: string, depth: number): React.ReactNode {
    const node = treeCache[dirPath];
    const isLoadingNode = loadingTreeDirs.has(dirPath);

    if (isLoadingNode && !node) {
      return (
        <div className="space-y-1.5 py-1.5" style={{ paddingLeft: `${depth * 14 + 12}px` }}>
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-4 w-28" />
        </div>
      );
    }

    if (!node) return null;

    return (
      <div>
        {node.directories.map((dir) => {
          const isExpanded = expandedDirs.has(dir.path);
          const isActiveDir = activeDirPath === dir.path;
          const isChildLoading = loadingTreeDirs.has(dir.path);
          return (
            <div key={dir.path}>
              <div
                className={`flex items-center justify-between gap-1.5 rounded-lg py-1 pr-2 text-xs transition-colors ${
                  isActiveDir
                    ? "bg-[var(--bg-surface)] text-[var(--text-strong)] font-medium"
                    : "text-[var(--text-body)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                }`}
                style={{ paddingLeft: `${depth * 14 + 6}px` }}
              >
                <div className="flex min-w-0 flex-1 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => handleToggleExpandDir(dir.path)}
                    aria-label={`${isExpanded ? "Collapse" : "Expand"} ${dir.name}`}
                    className="flex h-5 w-5 shrink-0 items-center justify-center rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    {isChildLoading ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : isExpanded ? (
                      <ChevronDown className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" />
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleSelectDirectory(dir.path)}
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left cursor-pointer"
                  >
                    {isExpanded ? (
                      <FolderOpen className="h-3.5 w-3.5 shrink-0 text-[var(--text-secondary)]" />
                    ) : (
                      <Folder className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                    )}
                    <span className="truncate">{dir.name}</span>
                  </button>
                </div>
                <span className="shrink-0 font-mono text-[10.5px] text-[var(--text-muted)]">
                  {dir.files_count}
                </span>
              </div>
              {isExpanded && renderTreeBranch(dir.path, depth + 1)}
            </div>
          );
        })}

        {node.files.map((fileItem) => {
          const isSelected = selectedFileSummary?.id === fileItem.id;
          return (
            <button
              key={fileItem.id}
              type="button"
              onClick={() =>
                handleSelectFile({
                  id: fileItem.id,
                  path: fileItem.path,
                  readableHint: isLikelyContentReadableFile(fileItem),
                })
              }
              className={`flex w-full items-center justify-between gap-2 rounded-lg py-1 pr-2 text-left text-xs transition-colors cursor-pointer ${
                isSelected
                  ? "bg-[var(--bg-surface)] text-[var(--text-strong)] font-medium"
                  : "text-[var(--text-body)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              }`}
              style={{ paddingLeft: `${depth * 14 + 26}px` }}
            >
              <span className="flex min-w-0 items-center gap-1.5">
                {fileItem.is_submodule ? (
                  <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                ) : (
                  <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                )}
                <span className="truncate">{fileItem.name}</span>
              </span>
              {fileItem.redactions_count > 0 && (
                <ShieldAlert className="h-3 w-3 shrink-0 text-[#F59E0B]" />
              )}
            </button>
          );
        })}
      </div>
    );
  }

  const syncDisplay = useMemo(
    () => formatGitHubSyncStatusDisplay(repository, syncStatusDetail),
    [repository, syncStatusDetail]
  );
  const syncBusy = syncDisplay.isActive || isSyncTriggering;

  const showEmptySnapshot = !filesLoading && !filesError && !snapshotMeta.hasSourceSnapshot;
  const pageStart = totalFiles === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + files.length, totalFiles);
  const hasPrevPage = offset > 0;
  const hasNextPage = offset + PAGE_LIMIT < totalFiles;

  const syncButtonLabel = syncBusy
    ? "Syncing..."
    : syncDisplay.isRetry
      ? "Retry Sync"
      : "Sync Repository";

  return (
    <div data-testid="repository-file-intelligence-workspace">
      {/* Three-Panel IDE Workspace Card */}
      <Card variant="glass" className="flex flex-col lg:h-[clamp(540px,calc(100dvh-116px),880px)]">
        <div className="flex shrink-0 flex-col gap-3 rounded-t-xl border-b border-[var(--border-divider)] px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <FolderGit2 className="h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
              <h2 className="truncate text-sm font-semibold text-[var(--text-primary)]">
                {repository.full_name} — File Intelligence
              </h2>
              <span className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--bg-recessed)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-secondary)]">
                <GitBranch className="h-3 w-3 text-[var(--text-muted)]" />
                {snapshotMeta.branch || repository.default_branch}
              </span>
              {snapshotMeta.commitSha && (
                <span className="rounded border border-[var(--border-default)] bg-[var(--bg-recessed)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-muted)]">
                  {snapshotMeta.commitSha.slice(0, 7)}
                </span>
              )}
              {snapshotMeta.classifierVersion && (
                <TypeBadge label={`v${snapshotMeta.classifierVersion}`} />
              )}
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              Snapshot-pinned repository directory tree, classification metadata, and sanitized source preview.
            </p>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {onTriggerSync && (
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={syncBusy || !syncDisplay.canSync}
                onClick={onTriggerSync}
              >
                {syncBusy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                {syncButtonLabel}
              </Button>
            )}
            {syncDisplay.isActive && onCancelSync && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={isSyncCancelling}
                onClick={onCancelSync}
              >
                {isSyncCancelling ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <XCircle className="h-3.5 w-3.5" />
                )}
                Cancel Sync
              </Button>
            )}
            <Button type="button" variant="secondary" size="sm" onClick={handleReloadSnapshot}>
              <RotateCw className="h-3.5 w-3.5" />
              Refresh Snapshot
            </Button>
            {onClose && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={onClose}
                aria-label="Close repository file explorer"
              >
                <X className="h-4 w-4" />
              </Button>
            )}
          </div>
        </div>

        {/* Live sync progress or failure banner */}
        {(syncBusy || syncDisplay.errorText) && (
          <div
            className={`flex flex-col gap-2 border-b border-[var(--border-divider)] px-5 py-2.5 sm:flex-row sm:items-center sm:justify-between ${
              syncDisplay.errorText
                ? "bg-[#EF4444]/10"
                : "bg-[var(--bg-recessed)]"
            }`}
          >
            <div className="flex items-center gap-2 text-xs text-[var(--text-primary)]">
              {syncBusy ? (
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--text-secondary)]" />
              ) : (
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[#EF4444]" />
              )}
              <span>
                {syncDisplay.errorText ||
                  (syncDisplay.progressText && syncDisplay.summaryText
                    ? `${syncDisplay.progressText} · ${syncDisplay.summaryText}`
                    : syncDisplay.progressText) ||
                  "Repository synchronization in progress..."}
              </span>
            </div>
            {syncDisplay.errorText && onTriggerSync && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={syncBusy || !syncDisplay.canSync}
                onClick={onTriggerSync}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Retry Sync
              </Button>
            )}
          </div>
        )}

        {/* Stale snapshot conflict alert */}
        {snapshotConflict && (
          <div className="flex flex-col gap-2.5 border-b border-[var(--border-divider)] bg-[#F59E0B]/10 px-5 py-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2 text-xs text-[var(--text-primary)]">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#F59E0B]" />
              <span>{snapshotConflict.message}</span>
            </div>
            <Button type="button" variant="primary" size="sm" onClick={handleReloadSnapshot}>
              <RotateCw className="h-3.5 w-3.5" />
              Reload Latest Snapshot
            </Button>
          </div>
        )}

        {showEmptySnapshot ? (
          <div className="p-6">
            <EmptyState
              icon={<FolderGit2 className="h-5 w-5" />}
              title={
                syncBusy
                  ? "Synchronizing Repository Snapshot..."
                  : "No Indexed Source Snapshot Yet"
              }
              description={
                syncBusy
                  ? `${syncDisplay.progressText || "Running tree discovery, source retrieval, and file classification"}. The explorer will update automatically when indexing finishes.`
                  : syncDisplay.errorText
                    ? syncDisplay.errorText
                    : snapshotMeta.syncScope === "tree_discovery"
                      ? "This repository currently has a tree-discovery checkpoint only. Run full synchronization to retrieve, redact, and classify source files."
                      : "No sanitized repository source snapshot has been indexed yet for this repository. Start synchronization to discover, redact, and classify source files."
              }
              action={
                onTriggerSync ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="sm"
                    disabled={syncBusy || !syncDisplay.canSync}
                    onClick={onTriggerSync}
                  >
                    {syncBusy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3.5 w-3.5" />
                    )}
                    {syncButtonLabel}
                  </Button>
                ) : undefined
              }
            />
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Sequential Mobile / Narrow Screen Switcher */}
            <div
              className="flex shrink-0 items-center gap-1.5 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3 py-2 lg:hidden"
              role="tablist"
              aria-label="Repository workspace panels"
            >
              <button
                type="button"
                role="tab"
                aria-selected={mobilePanel === "tree"}
                onClick={() => setMobilePanel("tree")}
                className={`inline-flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors cursor-pointer ${
                  mobilePanel === "tree"
                    ? "border-[var(--border-active)] bg-[var(--bg-card)] font-medium text-[var(--text-strong)]"
                    : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <Folder className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">Tree</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mobilePanel === "files"}
                onClick={() => setMobilePanel("files")}
                className={`inline-flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors cursor-pointer ${
                  mobilePanel === "files"
                    ? "border-[var(--border-active)] bg-[var(--bg-card)] font-medium text-[var(--text-strong)]"
                    : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <FileCode2 className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">Files ({totalFiles})</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mobilePanel === "preview"}
                onClick={() => setMobilePanel("preview")}
                className={`inline-flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors cursor-pointer ${
                  mobilePanel === "preview"
                    ? "border-[var(--border-active)] bg-[var(--bg-card)] font-medium text-[var(--text-strong)]"
                    : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <FileText className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">
                  {selectedFileSummary ? getFileBaseName(selectedFileSummary.path) : "Preview"}
                </span>
              </button>
            </div>

            {/* Three Horizontally Arranged IDE Panels */}
            <div
              className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(160px,23%)_minmax(225px,33%)_minmax(0,1fr)] xl:grid-cols-[24%_33%_minmax(0,1fr)] lg:divide-x divide-[var(--border-divider)]"
              data-testid="three-panel-workspace"
            >
              {/* Panel A: Directory Tree (Left, ~22-25%) */}
              <section
                aria-label="Directory Tree"
                data-testid="panel-directory-tree"
                className={`${
                  mobilePanel === "tree" ? "flex" : "hidden lg:flex"
                } min-h-0 min-w-0 flex-col bg-[var(--bg-card)] lg:rounded-bl-xl`}
              >
                <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3.5 py-2.5">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    Directory Tree
                  </span>
                  <div className="flex items-center gap-2">
                    {activeDirPath && (
                      <button
                        type="button"
                        onClick={() => handleSelectDirectory("")}
                        className="text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-strong)] cursor-pointer"
                      >
                        Root
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setMobilePanel("files")}
                      className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--bg-card)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-strong)] lg:hidden cursor-pointer"
                    >
                      <span>Files</span>
                      <ChevronRight className="h-3 w-3" />
                    </button>
                  </div>
                </div>

                <div className="min-h-0 max-h-[62dvh] flex-1 overflow-y-auto overflow-x-hidden p-2 lg:max-h-none">
                  <button
                    type="button"
                    onClick={() => handleSelectDirectory("")}
                    className={`mb-1 flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                      activeDirPath === ""
                        ? "bg-[var(--bg-surface)] font-medium text-[var(--text-strong)]"
                        : "text-[var(--text-body)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <FolderOpen className="h-3.5 w-3.5 shrink-0 text-[var(--text-secondary)]" />
                    <span className="truncate font-mono text-[11.5px]">/ (repository root)</span>
                  </button>

                  {treeError ? (
                    <div className="m-2 rounded-lg border border-[#EF4444]/30 bg-[#EF4444]/5 p-3 text-xs text-[var(--text-primary)]">
                      {treeError.message}
                    </div>
                  ) : (
                    renderTreeBranch("", 0)
                  )}
                </div>
              </section>

              {/* Panel B: File Explorer (Center, ~30-35%) */}
              <section
                aria-label="File Explorer"
                data-testid="panel-file-explorer"
                className={`${
                  mobilePanel === "files" ? "flex" : "hidden lg:flex"
                } min-h-0 min-w-0 flex-col bg-[var(--bg-card)]`}
              >
                {/* Fixed Toolbar & Filter Controls */}
                <div className="relative z-20 shrink-0 space-y-2 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3.5 py-2.5">
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setMobilePanel("tree")}
                      className="inline-flex shrink-0 items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--bg-card)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-strong)] lg:hidden cursor-pointer"
                      aria-label="Back to directory tree"
                    >
                      <ArrowLeft className="h-3 w-3" />
                      <span>Tree</span>
                    </button>
                    <div className="flex min-w-0 flex-wrap items-center gap-1 text-[11.5px]">
                      <button
                        type="button"
                        onClick={() => handleSelectDirectory("")}
                        className={`rounded px-1.5 py-0.5 font-mono transition-colors cursor-pointer ${
                          activeDirPath === ""
                            ? "bg-[var(--bg-card)] font-medium text-[var(--text-strong)]"
                            : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        root
                      </button>
                      {breadcrumbs.map((crumb) => (
                        <React.Fragment key={crumb.path}>
                          <span className="text-[var(--text-muted)]">/</span>
                          <button
                            type="button"
                            onClick={() => handleSelectDirectory(crumb.path)}
                            className={`max-w-[140px] truncate rounded px-1.5 py-0.5 font-mono transition-colors cursor-pointer ${
                              activeDirPath === crumb.path
                                ? "bg-[var(--bg-card)] font-medium text-[var(--text-strong)]"
                                : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                            }`}
                            title={crumb.label}
                          >
                            {crumb.label}
                          </button>
                        </React.Fragment>
                      ))}
                    </div>
                  </div>

                  {/* Search */}
                  <div className="relative">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                    <input
                      type="text"
                      value={searchInput}
                      onChange={(e) => setSearchInput(e.target.value)}
                      placeholder="Search file path..."
                      aria-label="Search repository files"
                      className="h-8 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-8 pr-7 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
                    />
                    {searchInput && (
                      <button
                        type="button"
                        onClick={() => {
                          setSearchInput("");
                          setDebouncedSearch("");
                          setOffset(0);
                        }}
                        aria-label="Clear search"
                        className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    )}
                  </div>

                  {/* Dropdown Filters */}
                  <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3 lg:grid-cols-2 xl:grid-cols-3">
                    <Dropdown
                      size="sm"
                      value={languageFilter}
                      onChange={(val) => {
                        setLanguageFilter(val);
                        setOffset(0);
                      }}
                      options={languageOptions}
                      className="w-full min-w-0"
                    />

                    <Dropdown
                      size="sm"
                      value={categoryFilter}
                      onChange={(val) => {
                        setCategoryFilter(val);
                        setOffset(0);
                      }}
                      options={CATEGORY_OPTIONS}
                      className="w-full min-w-0"
                    />

                    <Dropdown
                      size="sm"
                      value={sortValue}
                      onChange={(val) => {
                        setSortValue(val);
                        setOffset(0);
                      }}
                      options={SORT_OPTIONS}
                      className="col-span-2 w-full min-w-0 sm:col-span-1 lg:col-span-2 xl:col-span-1"
                    />
                  </div>

                  {/* Role Pills & Count */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div
                      className="inline-flex rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] p-0.5 text-[11px]"
                      role="group"
                      aria-label="Filter files by role"
                    >
                      {(
                        [
                          { id: "all", label: "All" },
                          { id: "tests", label: "Tests" },
                          { id: "exclude_generated", label: "Non-Gen" },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => {
                            setRoleFilter(opt.id);
                            setOffset(0);
                          }}
                          className={`rounded-lg px-2 py-0.5 transition-colors cursor-pointer ${
                            roleFilter === opt.id
                              ? "bg-[var(--bg-surface)] font-medium text-[var(--text-strong)]"
                              : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    <span className="font-mono text-[11px] text-[var(--text-muted)]">
                      {totalFiles} {totalFiles === 1 ? "file" : "files"}
                    </span>
                  </div>
                </div>

                {/* Independently Scrollable File List */}
                <div className="min-h-0 max-h-[58dvh] flex-1 overflow-y-auto overflow-x-hidden lg:max-h-none">
                  {filesLoading ? (
                    <div className="space-y-2 p-3.5">
                      {[1, 2, 3, 4, 5].map((idx) => (
                        <div
                          key={idx}
                          className="flex items-center justify-between rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3 py-2.5"
                        >
                          <div className="space-y-1.5">
                            <Skeleton className="h-3.5 w-40" />
                            <Skeleton className="h-3 w-28" />
                          </div>
                          <Skeleton className="h-5 w-14 rounded" />
                        </div>
                      ))}
                    </div>
                  ) : filesError ? (
                    <div className="p-4">
                      <div className="flex flex-col gap-3 rounded-xl border border-[#EF4444]/30 bg-[#EF4444]/5 p-3.5 sm:flex-row sm:items-center sm:justify-between">
                        <div className="flex items-start gap-2 text-xs text-[var(--text-primary)]">
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#EF4444]" />
                          <span>{filesError.message}</span>
                        </div>
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          onClick={handleReloadSnapshot}
                        >
                          Retry
                        </Button>
                      </div>
                    </div>
                  ) : files.length === 0 ? (
                    <div className="p-4">
                      <EmptyState
                        icon={<Search className="h-5 w-5" />}
                        title="No Matching Repository Files"
                        description="No files match your active directory path, search filter, or classification constraints."
                        action={
                          activeDirPath ||
                          searchInput ||
                          languageFilter ||
                          categoryFilter ||
                          roleFilter !== "all" ? (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              onClick={() => {
                                setActiveDirPath("");
                                setSearchInput("");
                                setDebouncedSearch("");
                                setLanguageFilter("");
                                setCategoryFilter("");
                                setRoleFilter("all");
                                setOffset(0);
                              }}
                            >
                              Clear Filters
                            </Button>
                          ) : undefined
                        }
                      />
                    </div>
                  ) : (
                    <table className="w-full table-fixed border-collapse text-left">
                      <thead className="sticky top-0 z-10 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[10.5px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                        <tr>
                          <th className="px-3.5 py-2">File</th>
                          <th className="hidden w-[108px] px-2.5 py-2 xl:table-cell">Type</th>
                          <th className="w-[94px] px-3.5 py-2 text-right">Size</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-divider)] text-xs">
                        {files.map((item) => {
                          const isSelected = selectedFileSummary?.id === item.id;
                          const fileName = getFileBaseName(item.path);
                          return (
                            <tr
                              key={item.id}
                              onClick={() =>
                                handleSelectFile({
                                  id: item.id,
                                  path: item.path,
                                  readableHint: isLikelyContentReadableFile(item),
                                })
                              }
                              className={`transition-colors cursor-pointer ${
                                isSelected
                                  ? "border-l-2 border-l-[var(--text-strong)] bg-[var(--bg-surface)]"
                                  : "hover:bg-[var(--bg-hover)]"
                              }`}
                            >
                              <td className="px-3.5 py-2.5 align-top">
                                <div className="min-w-0 space-y-0.5">
                                  <div className="flex min-w-0 items-center gap-1.5">
                                    {item.is_submodule ? (
                                      <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                                    ) : (
                                      <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                                    )}
                                    <span className="truncate font-medium text-[var(--text-primary)]">
                                      {fileName}
                                    </span>
                                  </div>
                                  <p
                                    className="truncate font-mono text-[10.5px] text-[var(--text-muted)]"
                                    title={item.path}
                                  >
                                    {item.path}
                                  </p>
                                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5 xl:hidden">
                                    {item.classification?.language && (
                                      <span className="text-[10.5px] text-[var(--text-body)]">
                                        {item.classification.language}
                                      </span>
                                    )}
                                    {item.classification?.category && (
                                      <TypeBadge label={item.classification.category} />
                                    )}
                                  </div>
                                </div>
                              </td>

                              <td className="hidden px-2.5 py-2.5 align-middle xl:table-cell">
                                <div className="min-w-0 space-y-1">
                                  <p className="truncate text-[11px] text-[var(--text-body)]">
                                    {item.classification?.language || "—"}
                                  </p>
                                  {item.classification?.category && (
                                    <TypeBadge label={item.classification.category} />
                                  )}
                                </div>
                              </td>

                              <td className="px-3.5 py-2.5 text-right align-middle whitespace-nowrap">
                                <div className="space-y-0.5">
                                  <p className="font-mono text-[11px] text-[var(--text-body)]">
                                    {formatFileSize(item.size_bytes)}
                                  </p>
                                  <div>
                                    {item.redaction_status === "quarantined" ? (
                                      <span className="inline-flex items-center rounded border border-[#EF4444]/30 bg-[#EF4444]/10 px-1.5 py-0.5 text-[10px] font-medium text-[#EF4444]">
                                        Quarantined
                                      </span>
                                    ) : item.redactions_count > 0 ? (
                                      <span className="inline-flex items-center gap-0.5 rounded border border-[#F59E0B]/30 bg-[#F59E0B]/10 px-1.5 py-0.5 text-[10px] font-medium text-[#F59E0B]">
                                        <Lock className="h-2.5 w-2.5" />
                                        {item.redactions_count}
                                      </span>
                                    ) : item.retrieval_status === "skipped" ? (
                                      <span className="text-[10.5px] text-[var(--text-muted)]">
                                        Skipped
                                      </span>
                                    ) : (
                                      <span className="text-[10.5px] text-[var(--text-muted)]">
                                        Clean
                                      </span>
                                    )}
                                  </div>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  )}
                </div>

                {/* Pagination Footer */}
                <div className="flex shrink-0 items-center justify-between gap-2 border-t border-[var(--border-divider)] bg-[var(--bg-card)] px-3.5 py-2 text-xs text-[var(--text-muted)]">
                  <span className="truncate">
                    {totalFiles === 0
                      ? "0 files"
                      : `${pageStart}–${pageEnd} of ${totalFiles}`}
                  </span>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={!hasPrevPage || filesLoading}
                      onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Prev
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={!hasNextPage || filesLoading}
                      onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              </section>

              {/* Panel C: File Preview (Right, remaining ~40-45%) */}
              <section
                aria-label="File Preview"
                data-testid="panel-file-preview"
                className={`${
                  mobilePanel === "preview" ? "flex" : "hidden lg:flex"
                } min-h-0 min-w-0 flex-col bg-[var(--bg-card)] lg:rounded-br-xl overflow-hidden`}
              >
                <GitHubFileDetailViewer
                  layoutMode="panel"
                  onBackToList={() => setMobilePanel("files")}
                  selectedFileSummary={selectedFileSummary}
                  detail={detail}
                  detailLoading={detailLoading}
                  detailError={detailError}
                  content={content}
                  contentLoading={contentLoading}
                  contentError={contentError}
                  onRetry={() => {
                    if (selectedFileSummary) {
                      loadSelectedFile(
                        { ...selectedFileSummary, readableHint: true },
                        { bypassCache: true }
                      );
                    }
                  }}
                  onReloadSnapshot={handleReloadSnapshot}
                />
              </section>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
