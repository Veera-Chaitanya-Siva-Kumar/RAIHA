import type {
  ActivityItem,
  AgentItem,
  DocumentInsightSlice,
  KnowledgeGrowthPoint,
  NotificationItem,
  StatCardConfig,
} from "@/types";

/**
 * Configurable placeholder dashboard statistics for Phase 1 UI.
 * Live backend aggregation will replace these baselines in Phase 4.
 */
export const DASHBOARD_BASELINE_STATS: StatCardConfig[] = [
  {
    id: "documents",
    value: "128",
    label: "Documents",
    subHighlight: "+12",
    subText: "this week",
    iconKey: "documents",
    sparkline: [22, 26, 23, 30, 34, 42, 46],
  },
  {
    id: "chunks",
    value: "24K",
    label: "Knowledge Chunks",
    subHighlight: "+4K",
    subText: "this week",
    iconKey: "chunks",
    sparkline: [14, 19, 21, 27, 32, 39, 48],
  },
  {
    id: "agents",
    value: "4",
    label: "Active Agents",
    subText: "Triage, RAG, Analysis, Report",
    iconKey: "agents",
    sparkline: [18, 28, 26, 35, 33, 41, 43],
  },
  {
    id: "sources",
    value: "6",
    label: "Connected Sources",
    subText: "GitHub, Internal Docs, Projects",
    iconKey: "sources",
    sparkline: [16, 24, 29, 27, 36, 39, 45],
  },
];

export const INITIAL_RECENT_ACTIVITY: ActivityItem[] = [
  {
    id: "act-1",
    title: "Annual_Report.pdf",
    description: "Document uploaded",
    timestamp: "2 min ago",
    iconKey: "document",
  },
  {
    id: "act-2",
    title: "GitHub repo analysis",
    description: "Analysis completed",
    timestamp: "18 min ago",
    iconKey: "github",
  },
  {
    id: "act-3",
    title: "Project Plan v1.2",
    description: "Report generated",
    timestamp: "1 hour ago",
    iconKey: "report",
  },
  {
    id: "act-4",
    title: "RAG Knowledge Base",
    description: "Dataset ingested",
    timestamp: "2 hours ago",
    iconKey: "database",
  },
  {
    id: "act-5",
    title: "AI Chat Session",
    description: "Technical query resolved",
    timestamp: "3 hours ago",
    iconKey: "chat",
  },
];

export const DOCUMENT_INSIGHTS_DATA: DocumentInsightSlice[] = [
  { name: "PDF", value: 42, color: "#EC4899" },
  { name: "DOCX", value: 28, color: "#3B82F6" },
  { name: "TXT", value: 18, color: "#2DD4BF" },
  { name: "Code", value: 20, color: "#818CF8" },
  { name: "Others", value: 20, color: "#F59E0B" },
];

export const KNOWLEDGE_GROWTH_SERIES: Record<string, KnowledgeGrowthPoint[]> = {
  "Last 7 Days": [
    { date: "Sep 28", chunks: 2000, label: "2K" },
    { date: "Sep 29", chunks: 5000, label: "5K" },
    { date: "Sep 30", chunks: 7000, label: "7K" },
    { date: "Oct 1", chunks: 9000, label: "9K" },
    { date: "Oct 2", chunks: 12000, label: "12K" },
    { date: "Oct 3", chunks: 15000, label: "15K" },
    { date: "Oct 4", chunks: 24000, label: "24K" },
  ],
  "Last 14 Days": [
    { date: "Sep 21", chunks: 1200, label: "1.2K" },
    { date: "Sep 23", chunks: 2400, label: "2.4K" },
    { date: "Sep 25", chunks: 4100, label: "4.1K" },
    { date: "Sep 27", chunks: 5800, label: "5.8K" },
    { date: "Sep 29", chunks: 9200, label: "9.2K" },
    { date: "Oct 1", chunks: 14500, label: "14.5K" },
    { date: "Oct 4", chunks: 24000, label: "24K" },
  ],
  "Last 30 Days": [
    { date: "Sep 5", chunks: 800, label: "0.8K" },
    { date: "Sep 10", chunks: 3200, label: "3.2K" },
    { date: "Sep 15", chunks: 6400, label: "6.4K" },
    { date: "Sep 20", chunks: 10800, label: "10.8K" },
    { date: "Sep 25", chunks: 14900, label: "14.9K" },
    { date: "Sep 30", chunks: 18700, label: "18.7K" },
    { date: "Oct 4", chunks: 24000, label: "24K" },
  ],
};

export const INITIAL_AGENTS: AgentItem[] = [
  {
    id: "agent-triage",
    name: "Triage Agent",
    description: "Bug triage and categorization",
    status: "Active",
    iconKey: "triage",
    tasksCompleted: 38,
  },
  {
    id: "agent-rag",
    name: "RAG Agent",
    description: "Knowledge retrieval and search",
    status: "Active",
    iconKey: "rag",
    tasksCompleted: 142,
  },
  {
    id: "agent-analysis",
    name: "Analysis Agent",
    description: "Code and document analysis",
    status: "Active",
    iconKey: "analysis",
    tasksCompleted: 64,
  },
  {
    id: "agent-report",
    name: "Report Agent",
    description: "Generate structured reports",
    status: "Idle",
    iconKey: "report",
    tasksCompleted: 19,
  },
];

export const INITIAL_NOTIFICATIONS: NotificationItem[] = [
  {
    id: "notif-1",
    title: "Analysis Agent completed repository scan",
    description: "GitHub architecture summary ready for review.",
    time: "18m ago",
    read: false,
  },
  {
    id: "notif-2",
    title: "RAG index refreshed",
    description: "Dataset_50k.csv vectorized (demo sample state).",
    time: "2h ago",
    read: false,
  },
  {
    id: "notif-3",
    title: "Report Agent transitioned to Idle",
    description: "Project Plan v1.2 export finished cleanly.",
    time: "3h ago",
    read: true,
  },
];
