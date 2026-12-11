import assert from "node:assert/strict";
import test from "node:test";
import {
  THEME_BOOT_SCRIPT,
  THEME_STORAGE_KEY,
  applyThemeToDocument,
  getThemeServerSnapshot,
  persistThemeToStorage,
  readThemeFromStorage,
  resolveStoredTheme,
  setActiveTheme,
  subscribeTheme,
} from "../themeUtils";

test("resolveStoredTheme defaults to dark and preserves light cleanly", () => {
  assert.equal(resolveStoredTheme(null), "dark");
  assert.equal(resolveStoredTheme(undefined), "dark");
  assert.equal(resolveStoredTheme(""), "dark");
  assert.equal(resolveStoredTheme("invalid"), "dark");
  assert.equal(resolveStoredTheme("dark"), "dark");
  assert.equal(resolveStoredTheme("light"), "light");
});

test("persistThemeToStorage, readThemeFromStorage, and applyThemeToDocument roundtrip", () => {
  const store = new Map<string, string>();
  const classes = new Set<string>(["dark"]);
  const attrs = new Map<string, string>();
  const styleObj: Record<string, string> = {};

  (globalThis as Record<string, unknown>).window = {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => {
        store.set(k, v);
      },
    },
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  (globalThis as Record<string, unknown>).document = {
    documentElement: {
      classList: {
        add: (c: string) => classes.add(c),
        remove: (...cs: string[]) => cs.forEach((c) => classes.delete(c)),
      },
      setAttribute: (k: string, v: string) => attrs.set(k, v),
      style: styleObj,
    },
  };

  try {
    assert.equal(readThemeFromStorage(), "dark");
    assert.equal(getThemeServerSnapshot(), "dark");
    persistThemeToStorage("light");
    assert.equal(store.get(THEME_STORAGE_KEY), "light");
    assert.equal(readThemeFromStorage(), "light");

    let notifyCount = 0;
    const unsub = subscribeTheme(() => {
      notifyCount++;
    });
    setActiveTheme("light");
    assert.equal(notifyCount, 1);
    unsub();

    applyThemeToDocument("light");
    assert.equal(classes.has("light"), true);
    assert.equal(classes.has("dark"), false);
    assert.equal(attrs.get("data-theme"), "light");
    assert.equal(styleObj.colorScheme, "light");

    applyThemeToDocument("dark");
    assert.equal(classes.has("dark"), true);
    assert.equal(classes.has("light"), false);
    assert.equal(attrs.get("data-theme"), "dark");
    assert.equal(styleObj.colorScheme, "dark");

    // Verify synchronous pre-paint boot script applies stored light theme
    store.set(THEME_STORAGE_KEY, "light");
    const runBoot = new Function(THEME_BOOT_SCRIPT);
    runBoot();
    assert.equal(classes.has("light"), true);
    assert.equal(attrs.get("data-theme"), "light");
  } finally {
    delete (globalThis as Record<string, unknown>).window;
    delete (globalThis as Record<string, unknown>).document;
  }
});
