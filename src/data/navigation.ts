export interface NavItem {
  id: string;
  label: string;
  href: string;
  icon:
    | "dashboard"
    | "chat"
    | "documents"
    | "knowledge"
    | "agents"
    | "github"
    | "projects"
    | "reports"
    | "team"
    | "settings";
  phase: 1 | 2 | 3;
}

export const SIDEBAR_NAV_ITEMS: NavItem[] = [
  { id: "dashboard", label: "Dashboard", href: "/", icon: "dashboard", phase: 1 },
  { id: "ai-chat", label: "AI Chat", href: "/ai-chat", icon: "chat", phase: 1 },
  { id: "documents", label: "Documents", href: "/documents", icon: "documents", phase: 1 },
  { id: "knowledge-base", label: "Knowledge Base", href: "/knowledge-base", icon: "knowledge", phase: 2 },
  { id: "agents", label: "Agents", href: "/agents", icon: "agents", phase: 2 },
  { id: "github-analysis", label: "GitHub Analysis", href: "/github-analysis", icon: "github", phase: 2 },
  { id: "projects", label: "Projects", href: "/projects", icon: "projects", phase: 3 },
  { id: "reports", label: "Reports", href: "/reports", icon: "reports", phase: 3 },
  { id: "team", label: "Team", href: "/team", icon: "team", phase: 3 },
  { id: "settings", label: "Settings", href: "/settings", icon: "settings", phase: 3 },
];
