"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
import { useAuth } from "@/context/AuthContext";
import { INITIAL_CONVERSATIONS } from "@/data/chat";
import { ApiError } from "@/lib/api/client";
import {
  deleteDocumentApi,
  downloadDocumentBlob,
  fetchDocuments,
  retryDocumentEmbeddingApi,
  retryDocumentProcessingApi,
  uploadDocumentApi,
} from "@/lib/api/documents";
import {
  createProjectApi,
  deleteProjectApi,
  fetchProjects,
  updateProjectApi,
} from "@/lib/api/projects";
import { fetchSettingsWorkspace } from "@/lib/api/settings";
import type {
  ApiDocument,
  ApiProcessingJob,
  ApiProject,
  ApiUserPreferences,
  ProjectCreatePayload,
  ProjectUpdatePayload,
} from "@/lib/api/types";
import {
  shouldEmitNotification,
  type NotificationCategory,
} from "@/lib/notifications/notificationPreferences";
import {
  getThemeServerSnapshot,
  readThemeFromStorage,
  setActiveTheme,
  subscribeTheme,
  type ThemeMode,
} from "@/lib/theme/themeUtils";
import type {
  ActivityItem,
  ChatConversation,
  ChatConversationScope,
  ChatMessage,
  DocumentItem,
  NotificationItem,
  PendingChatDispatch,
  ProjectItem,
  ToastMessage,
} from "@/types";
import {
  formatFileSize,
  formatRelativeTime,
  normalizeDocumentType,
} from "@/utils/format";

interface AppContextValue {
  documents: DocumentItem[];
  documentsTotal: number;
  embeddingEnabled: boolean;
  isLoadingDocuments: boolean;
  documentsError: string | null;
  refreshDocuments: () => Promise<void>;
  uploadDocument: (params: {
    file: File;
    projectId?: string | null;
    onProgress?: (percent: number) => void;
  }) => Promise<DocumentItem>;
  deleteDocument: (id: string) => Promise<void>;
  downloadDocument: (doc: DocumentItem) => Promise<void>;
  retryDocumentProcessing: (id: string) => Promise<ApiProcessingJob>;
  retryDocumentEmbedding: (id: string) => Promise<ApiProcessingJob>;

  projects: ProjectItem[];
  projectsTotal: number;
  isLoadingProjects: boolean;
  projectsError: string | null;
  refreshProjects: () => Promise<void>;
  createProject: (payload: ProjectCreatePayload) => Promise<ProjectItem>;
  updateProject: (
    projectId: string,
    payload: ProjectUpdatePayload
  ) => Promise<ProjectItem>;
  deleteProject: (projectId: string) => Promise<void>;

  activities: ActivityItem[];

  conversations: ChatConversation[];
  activeConversationId: string;
  setActiveConversationId: (id: string) => void;
  createConversation: (
    initialPrompt?: string,
    scope?: ChatConversationScope
  ) => string;
  pendingChatDispatch: PendingChatDispatch | null;
  acknowledgePendingChatDispatch: (dispatchId: string) => void;
  appendMessage: (conversationId: string, message: ChatMessage) => void;
  updateMessageFeedback: (
    conversationId: string,
    messageId: string,
    feedback: "up" | "down" | null
  ) => void;
  replaceAssistantMessage: (
    conversationId: string,
    messageId: string,
    replacement: string | Partial<ChatMessage>
  ) => void;

  notifications: NotificationItem[];
  unreadNotificationsCount: number;
  markAllNotificationsRead: () => void;
  userPreferences: ApiUserPreferences | null;
  refreshPreferences: () => Promise<void>;
  notifyEvent: (event: {
    title: string;
    description?: string;
    category?: NotificationCategory;
    variant?: ToastMessage["variant"];
    toast?: boolean;
  }) => void;

  theme: ThemeMode;
  toggleTheme: () => void;

  globalSearchOpen: boolean;
  setGlobalSearchOpen: (open: boolean) => void;

  isMobileSidebarOpen: boolean;
  setIsMobileSidebarOpen: (open: boolean) => void;

  isNewTaskModalOpen: boolean;
  setIsNewTaskModalOpen: (open: boolean) => void;

  toasts: ToastMessage[];
  addToast: (toast: Omit<ToastMessage, "id">) => void;
  dismissToast: (id: string) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

function mapApiProject(p: ApiProject): ProjectItem {
  return {
    id: p.id,
    name: p.name,
    description: p.description,
    ownerId: p.owner_id,
    status: p.status ?? "active",
    documentCount: p.document_count ?? 0,
    createdAt: p.created_at,
    updatedAt: p.updated_at,
  };
}

function mapApiDocument(
  d: ApiDocument,
  projectNames: Map<string, string>
): DocumentItem {
  const projectName = d.project_id
    ? projectNames.get(d.project_id) ?? "Assigned Project"
    : "Unassigned";

  return {
    id: d.id,
    name: d.original_filename,
    serverFilename: d.filename,
    type: normalizeDocumentType(d.file_type),
    mimeType: d.mime_type,
    project: projectName,
    projectId: d.project_id,
    sizeBytes: d.file_size,
    sizeLabel: formatFileSize(d.file_size),
    uploadedAt: formatRelativeTime(d.created_at),
    uploadedTimestamp: Date.parse(d.created_at) || Date.now(),
    processingStatus: d.processing_status,
    embeddingStatus: d.embedding_status ?? "pending",
    embeddedModel: d.embedded_model ?? null,
    embeddedDimensions: d.embedded_dimensions ?? null,
    embeddedAt: d.embedded_at ?? null,
    embeddingErrorCode: d.embedding_error_code ?? null,
  };
}

export function AppProvider({ children }: { children: React.ReactNode }) {
  const { accessToken, isAuthenticated, user } = useAuth();
  const activeUserId = isAuthenticated ? (user?.id ?? null) : null;

  const [rawProjects, setRawProjects] = useState<ApiProject[]>([]);
  const [projectsTotal, setProjectsTotal] = useState(0);
  const [isLoadingProjects, setIsLoadingProjects] = useState(false);
  const [projectsError, setProjectsError] = useState<string | null>(null);

  const [rawDocuments, setRawDocuments] = useState<ApiDocument[]>([]);
  const [documentsTotal, setDocumentsTotal] = useState(0);
  const [rawEmbeddingEnabled, setRawEmbeddingEnabled] = useState(false);
  const [isLoadingDocuments, setIsLoadingDocuments] = useState(false);
  const [documentsError, setDocumentsError] = useState<string | null>(null);

  const [conversations, setConversations] =
    useState<ChatConversation[]>(INITIAL_CONVERSATIONS);
  const [activeConversationId, setActiveConversationId] = useState<string>(
    INITIAL_CONVERSATIONS[0].id
  );
  const [pendingChatDispatch, setPendingChatDispatch] =
    useState<PendingChatDispatch | null>(null);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [userPreferences, setUserPreferences] =
    useState<ApiUserPreferences | null>(null);
  const lastOwnerRef = React.useRef<string | null>(activeUserId);
  const lastDispatchRef = React.useRef<PendingChatDispatch | null>(null);

  // Prevent conversation state or pending dispatch leakage across user logouts or account switches
  useEffect(() => {
    if (lastOwnerRef.current !== activeUserId) {
      lastOwnerRef.current = activeUserId;
      lastDispatchRef.current = null;
      setPendingChatDispatch(null);
      setConversations(INITIAL_CONVERSATIONS);
      setActiveConversationId(INITIAL_CONVERSATIONS[0].id);
      setUserPreferences(null);
      setNotifications([]);
    }
  }, [activeUserId]);
  const theme = useSyncExternalStore(
    subscribeTheme,
    readThemeFromStorage,
    getThemeServerSnapshot
  );
  const [globalSearchOpen, setGlobalSearchOpen] = useState(false);
  const [isMobileSidebarOpen, setIsMobileSidebarOpen] = useState(false);
  const [isNewTaskModalOpen, setIsNewTaskModalOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const addToast = useCallback(
    (toast: Omit<ToastMessage, "id">) => {
      if (
        toast.category &&
        toast.variant !== "error" &&
        !shouldEmitNotification(userPreferences, toast.category)
      ) {
        return;
      }
      const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      setToasts((prev) => [...prev.slice(-3), { ...toast, id }]);
      setTimeout(() => {
        dismissToast(id);
      }, 4200);
    },
    [dismissToast, userPreferences]
  );

  const notifyEvent = useCallback(
    ({
      title,
      description,
      category = "general",
      variant = "default",
      toast = true,
    }: {
      title: string;
      description?: string;
      category?: NotificationCategory;
      variant?: ToastMessage["variant"];
      toast?: boolean;
    }) => {
      if (!shouldEmitNotification(userPreferences, category)) {
        return;
      }
      setNotifications((prev) => [
        {
          id: `notif-${Date.now()}-${Math.random().toString(36).slice(2, 5)}`,
          title,
          description: description ?? "",
          time: "Just now",
          read: false,
        },
        ...prev.slice(0, 9),
      ]);
      if (toast) {
        addToast({ title, description, variant, category });
      }
    },
    [addToast, userPreferences]
  );

  const refreshPreferences = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const ws = await fetchSettingsWorkspace();
      setUserPreferences(ws.preferences);
    } catch {
      // Keep existing cached preferences cleanly
    }
  }, [isAuthenticated]);

  const refreshProjects = useCallback(async () => {
    if (!isAuthenticated) return;
    setIsLoadingProjects(true);
    setProjectsError(null);
    try {
      const res = await fetchProjects(200, 0);
      setRawProjects(res.items);
      setProjectsTotal(res.total);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Failed to load projects from backend.";
      setProjectsError(msg);
    } finally {
      setIsLoadingProjects(false);
    }
  }, [isAuthenticated]);

  const refreshDocuments = useCallback(async () => {
    if (!isAuthenticated) return;
    setIsLoadingDocuments(true);
    setDocumentsError(null);
    try {
      const res = await fetchDocuments({ limit: 200, offset: 0 });
      setRawDocuments(res.items);
      setDocumentsTotal(res.total);
      setRawEmbeddingEnabled(Boolean(res.embedding_enabled));
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Failed to load documents from backend.";
      setDocumentsError(msg);
    } finally {
      setIsLoadingDocuments(false);
    }
  }, [isAuthenticated]);

  // Synchronize workspace state with PostgreSQL on login
  useEffect(() => {
    if (!isAuthenticated) return;
    let cancelled = false;

    async function syncWorkspace() {
      const [projRes, docRes, settingsRes] = await Promise.allSettled([
        fetchProjects(200, 0),
        fetchDocuments({ limit: 200, offset: 0 }),
        fetchSettingsWorkspace(),
      ]);
      if (cancelled) return;

      if (settingsRes.status === "fulfilled") {
        setUserPreferences(settingsRes.value.preferences);
      }

      if (projRes.status === "fulfilled") {
        setRawProjects(projRes.value.items);
        setProjectsTotal(projRes.value.total);
        setProjectsError(null);
      } else {
        const err = projRes.reason;
        setProjectsError(
          err instanceof ApiError
            ? err.message
            : "Failed to load projects from backend."
        );
      }

      if (docRes.status === "fulfilled") {
        setRawDocuments(docRes.value.items);
        setDocumentsTotal(docRes.value.total);
        setRawEmbeddingEnabled(Boolean(docRes.value.embedding_enabled));
        setDocumentsError(null);
      } else {
        const err = docRes.reason;
        setDocumentsError(
          err instanceof ApiError
            ? err.message
            : "Failed to load documents from backend."
        );
      }
    }

    void syncWorkspace();
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated]);

  const projects = useMemo(
    () => (isAuthenticated ? rawProjects.map(mapApiProject) : []),
    [isAuthenticated, rawProjects]
  );

  const projectNameMap = useMemo(() => {
    const map = new Map<string, string>();
    if (!isAuthenticated) return map;
    for (const p of rawProjects) {
      map.set(p.id, p.name);
    }
    return map;
  }, [isAuthenticated, rawProjects]);

  const documents = useMemo(
    () =>
      isAuthenticated
        ? rawDocuments.map((d) => mapApiDocument(d, projectNameMap))
        : [],
    [isAuthenticated, rawDocuments, projectNameMap]
  );

  const effectiveDocumentsTotal = isAuthenticated ? documentsTotal : 0;
  const effectiveEmbeddingEnabled = isAuthenticated ? rawEmbeddingEnabled : false;
  const effectiveProjectsTotal = isAuthenticated ? projectsTotal : 0;
  const effectiveNotifications = useMemo(
    () => (isAuthenticated ? notifications : []),
    [isAuthenticated, notifications]
  );

  // Derive real activity strictly from PostgreSQL documents & projects
  const activities = useMemo<ActivityItem[]>(() => {
    if (!isAuthenticated) return [];
    const events: Array<{ sortTs: number; item: ActivityItem }> = [];

    for (const doc of rawDocuments) {
      const ts = Date.parse(doc.created_at) || 0;
      events.push({
        sortTs: ts,
        item: {
          id: `doc-${doc.id}`,
          title: doc.original_filename,
          description: `Document uploaded (${doc.processing_status})`,
          timestamp: formatRelativeTime(doc.created_at),
          iconKey: "document",
        },
      });
    }

    for (const proj of rawProjects) {
      const ts = Date.parse(proj.updated_at || proj.created_at) || 0;
      events.push({
        sortTs: ts,
        item: {
          id: `proj-${proj.id}`,
          title: proj.name,
          description: "Project workspace",
          timestamp: formatRelativeTime(proj.updated_at || proj.created_at),
          iconKey: "project",
        },
      });
    }

    return events
      .sort((a, b) => b.sortTs - a.sortTs)
      .slice(0, 5)
      .map((entry) => entry.item);
  }, [isAuthenticated, rawDocuments, rawProjects]);

  const uploadDocument = useCallback(
    async ({
      file,
      projectId,
      onProgress,
    }: {
      file: File;
      projectId?: string | null;
      onProgress?: (percent: number) => void;
    }): Promise<DocumentItem> => {
      const created = await uploadDocumentApi({
        file,
        projectId,
        accessToken,
        onProgress,
      });
      await refreshDocuments();
      if (shouldEmitNotification(userPreferences, "document_status")) {
        setNotifications((prev) => [
          {
            id: `notif-${Date.now()}`,
            title: `${created.original_filename} uploaded`,
            description: `Stored securely (${formatFileSize(created.file_size)}).`,
            time: "Just now",
            read: false,
          },
          ...prev.slice(0, 9),
        ]);
      }
      return mapApiDocument(created, projectNameMap);
    },
    [accessToken, projectNameMap, refreshDocuments, userPreferences]
  );

  const deleteDocument = useCallback(
    async (id: string) => {
      await deleteDocumentApi(id);
      await refreshDocuments();
    },
    [refreshDocuments]
  );

  const downloadDocument = useCallback(
    async (doc: DocumentItem) => {
      const blob = await downloadDocumentBlob(doc.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = doc.name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    },
    []
  );

  const retryDocumentProcessing = useCallback(
    async (id: string): Promise<ApiProcessingJob> => {
      const job = await retryDocumentProcessingApi(id);
      await refreshDocuments();
      return job;
    },
    [refreshDocuments]
  );

  const retryDocumentEmbedding = useCallback(
    async (id: string): Promise<ApiProcessingJob> => {
      const job = await retryDocumentEmbeddingApi(id);
      await refreshDocuments();
      return job;
    },
    [refreshDocuments]
  );

  const createProject = useCallback(
    async (payload: ProjectCreatePayload): Promise<ProjectItem> => {
      const created = await createProjectApi(payload);
      await refreshProjects();
      if (shouldEmitNotification(userPreferences, "general")) {
        setNotifications((prev) => [
          {
            id: `notif-${Date.now()}`,
            title: `Project "${created.name}" created`,
            description: "Saved to PostgreSQL.",
            time: "Just now",
            read: false,
          },
          ...prev.slice(0, 9),
        ]);
      }
      return mapApiProject(created);
    },
    [refreshProjects, userPreferences]
  );

  const updateProject = useCallback(
    async (
      projectId: string,
      payload: ProjectUpdatePayload
    ): Promise<ProjectItem> => {
      const updated = await updateProjectApi(projectId, payload);
      await refreshProjects();
      return mapApiProject(updated);
    },
    [refreshProjects]
  );

  const deleteProject = useCallback(
    async (projectId: string) => {
      await deleteProjectApi(projectId);
      await Promise.all([refreshProjects(), refreshDocuments()]);
    },
    [refreshDocuments, refreshProjects]
  );

  const acknowledgePendingChatDispatch = useCallback((dispatchId: string) => {
    setPendingChatDispatch((prev) =>
      prev && prev.dispatchId === dispatchId ? null : prev
    );
  }, []);

  const createConversation = useCallback(
    (initialPrompt?: string, scope?: ChatConversationScope) => {
      const trimmed = initialPrompt?.trim();
      const normalizedScope: ChatConversationScope | undefined = scope
        ? {
            documentId: scope.documentId ?? null,
            projectId: scope.projectId ?? null,
          }
        : undefined;

      if (trimmed) {
        const recent = lastDispatchRef.current;
        const now = Date.now();
        if (
          recent &&
          now - recent.createdAt < 800 &&
          recent.question === trimmed &&
          (recent.scope.documentId ?? null) === (normalizedScope?.documentId ?? null) &&
          (recent.scope.projectId ?? null) === (normalizedScope?.projectId ?? null)
        ) {
          setActiveConversationId(recent.conversationId);
          return recent.conversationId;
        }
      }

      const id = `conv-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      const title = trimmed
        ? trimmed.slice(0, 40) + (trimmed.length > 40 ? "..." : "")
        : "New AI Session";

      const newConv: ChatConversation = {
        id,
        title,
        lastActivity: "Just now",
        iconKey: normalizedScope?.documentId ? "document" : "chat",
        scope: normalizedScope,
        messages: trimmed
          ? [
              {
                id: `msg-u-${Date.now()}`,
                role: "user",
                content: trimmed,
                timestamp: "Just now",
              },
            ]
          : [],
      };
      setConversations((prev) => [newConv, ...prev]);
      setActiveConversationId(id);

      if (trimmed) {
        const dispatch: PendingChatDispatch = {
          dispatchId: `disp-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          conversationId: id,
          question: trimmed,
          scope: {
            documentId: normalizedScope?.documentId ?? null,
            projectId: normalizedScope?.projectId ?? null,
          },
          createdAt: Date.now(),
        };
        lastDispatchRef.current = dispatch;
        setPendingChatDispatch(dispatch);
      }
      return id;
    },
    []
  );

  const appendMessage = useCallback(
    (conversationId: string, message: ChatMessage) => {
      setConversations((prev) =>
        prev.map((c) => {
          if (c.id !== conversationId) return c;
          const isFirstUserMsg =
            c.messages.length === 0 && message.role === "user";
          const nextTitle = isFirstUserMsg
            ? message.content.slice(0, 38) +
              (message.content.length > 38 ? "..." : "")
            : c.title;
          return {
            ...c,
            title: nextTitle,
            lastActivity: "Just now",
            messages: [...c.messages, message],
          };
        })
      );
    },
    []
  );

  const updateMessageFeedback = useCallback(
    (conversationId: string, messageId: string, feedback: "up" | "down" | null) => {
      setConversations((prev) =>
        prev.map((c) =>
          c.id === conversationId
            ? {
                ...c,
                messages: c.messages.map((m) =>
                  m.id === messageId ? { ...m, feedback } : m
                ),
              }
            : c
        )
      );
    },
    []
  );

  const replaceAssistantMessage = useCallback(
    (
      conversationId: string,
      messageId: string,
      replacement: string | Partial<ChatMessage>
    ) => {
      const patch: Partial<ChatMessage> =
        typeof replacement === "string"
          ? { content: replacement }
          : replacement;
      setConversations((prev) =>
        prev.map((c) =>
          c.id === conversationId
            ? {
                ...c,
                lastActivity: "Just now",
                messages: c.messages.map((m) =>
                  m.id === messageId
                    ? { ...m, ...patch, timestamp: "Just now" }
                    : m
                ),
              }
            : c
        )
      );
    },
    []
  );

  const markAllNotificationsRead = useCallback(() => {
    setNotifications((prev) => prev.map((n) => ({ ...n, read: true })));
  }, []);

  const toggleTheme = useCallback(() => {
    const current = readThemeFromStorage();
    const next: ThemeMode = current === "dark" ? "light" : "dark";
    setActiveTheme(next);
    addToast({
      title: next === "light" ? "Light mode enabled" : "Dark mode enabled",
      variant: "default",
    });
  }, [addToast]);

  const unreadNotificationsCount = useMemo(
    () => effectiveNotifications.filter((n) => !n.read).length,
    [effectiveNotifications]
  );

  const value: AppContextValue = {
    documents,
    documentsTotal: effectiveDocumentsTotal,
    embeddingEnabled: effectiveEmbeddingEnabled,
    isLoadingDocuments,
    documentsError: isAuthenticated ? documentsError : null,
    refreshDocuments,
    uploadDocument,
    deleteDocument,
    downloadDocument,
    retryDocumentProcessing,
    retryDocumentEmbedding,
    projects,
    projectsTotal: effectiveProjectsTotal,
    isLoadingProjects,
    projectsError: isAuthenticated ? projectsError : null,
    refreshProjects,
    createProject,
    updateProject,
    deleteProject,
    activities,
    conversations,
    activeConversationId,
    setActiveConversationId,
    createConversation,
    pendingChatDispatch,
    acknowledgePendingChatDispatch,
    appendMessage,
    updateMessageFeedback,
    replaceAssistantMessage,
    notifications: effectiveNotifications,
    unreadNotificationsCount,
    markAllNotificationsRead,
    userPreferences,
    refreshPreferences,
    notifyEvent,
    theme,
    toggleTheme,
    globalSearchOpen,
    setGlobalSearchOpen,
    isMobileSidebarOpen,
    setIsMobileSidebarOpen,
    isNewTaskModalOpen,
    setIsNewTaskModalOpen,
    toasts,
    addToast,
    dismissToast,
  };

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp() {
  const ctx = useContext(AppContext);
  if (!ctx) {
    throw new Error("useApp must be used inside AppProvider");
  }
  return ctx;
}
