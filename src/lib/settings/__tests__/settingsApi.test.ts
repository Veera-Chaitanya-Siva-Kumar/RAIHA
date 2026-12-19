import test from "node:test";
import assert from "node:assert/strict";

import { API_BASE_URL, configureApiAuth } from "@/lib/api/client";
import {
  changePasswordApi,
  fetchSettingsWorkspace,
  updatePreferencesApi,
  updateProfileApi,
} from "@/lib/api/settings";

test("Settings API helpers build clean routes without duplicate /api/v1", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string }> = [];

  configureApiAuth({
    getAccessToken: () => "test-settings-token",
    refreshAccessToken: async () => null,
    onSessionExpired: () => {},
  });

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
        ? input.toString()
        : input.url;
    captured.push({ url, method: init?.method });
    return new Response(JSON.stringify({ message: "ok" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  try {
    await fetchSettingsWorkspace();
    await updateProfileApi({ full_name: "Alice" });
    await updatePreferencesApi({
      preferred_ai_provider: "gemini",
      preferred_ai_model: "gemini-3.8-flash",
      theme_preference: "light",
    });
    await changePasswordApi({
      current_password: "OldPassword1",
      new_password: "NewPassword2",
    });

    assert.equal(captured.length, 4);
    for (const req of captured) {
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"));
    }

    assert.equal(new URL(captured[0].url).pathname, "/api/v1/settings");
    assert.equal(new URL(captured[1].url).pathname, "/api/v1/settings/profile");
    assert.equal(captured[1].method, "PATCH");
    assert.equal(new URL(captured[2].url).pathname, "/api/v1/settings/preferences");
    assert.equal(captured[2].method, "PATCH");
    assert.equal(
      new URL(captured[3].url).pathname,
      "/api/v1/settings/security/password"
    );
    assert.equal(captured[3].method, "POST");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
