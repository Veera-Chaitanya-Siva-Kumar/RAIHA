export type ThemeMode = "dark" | "light";

export const THEME_STORAGE_KEY = "raiha-theme";

const themeListeners = new Set<() => void>();

export function resolveStoredTheme(rawValue: string | null | undefined): ThemeMode {
  return rawValue === "light" ? "light" : "dark";
}

export function applyThemeToDocument(theme: ThemeMode): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.classList.remove("dark", "light");
  root.classList.add(theme);
  root.setAttribute("data-theme", theme);
  root.style.colorScheme = theme;
}

export function readThemeFromStorage(): ThemeMode {
  if (typeof window === "undefined") return "dark";
  try {
    return resolveStoredTheme(window.localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return "dark";
  }
}

export function persistThemeToStorage(theme: ThemeMode): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Ignore storage quota / privacy mode errors cleanly
  }
}

export function setActiveTheme(next: ThemeMode): void {
  persistThemeToStorage(next);
  applyThemeToDocument(next);
  themeListeners.forEach((listener) => listener());
}

export function subscribeTheme(listener: () => void): () => void {
  themeListeners.add(listener);
  if (typeof window === "undefined") {
    return () => {
      themeListeners.delete(listener);
    };
  }
  const onStorage = (e: StorageEvent) => {
    if (e.key === THEME_STORAGE_KEY) {
      applyThemeToDocument(readThemeFromStorage());
      listener();
    }
  };
  window.addEventListener("storage", onStorage);
  return () => {
    themeListeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

export function getThemeServerSnapshot(): ThemeMode {
  return "dark";
}

/**
 * Synchronous inline boot script injected into <head> so stored light/dark theme
 * is applied to <html> before first paint without flash or hydration errors.
 */
export const THEME_BOOT_SCRIPT = `(() => {
  try {
    var saved = window.localStorage.getItem('${THEME_STORAGE_KEY}');
    var theme = saved === 'light' ? 'light' : 'dark';
    var root = document.documentElement;
    root.classList.remove('dark', 'light');
    root.classList.add(theme);
    root.setAttribute('data-theme', theme);
    root.style.colorScheme = theme;
  } catch (e) {}
})();`;
