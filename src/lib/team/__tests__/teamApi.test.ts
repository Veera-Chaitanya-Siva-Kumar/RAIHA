import test from "node:test";
import assert from "node:assert/strict";

import { API_BASE_URL, configureApiAuth } from "@/lib/api/client";
import {
  acceptTeamInvitationByTokenApi,
  createTeamInvitationApi,
  fetchTeamDashboard,
  rejectTeamInvitationByTokenApi,
  removeTeamMemberApi,
  resendTeamInvitationApi,
  revokeTeamInvitationApi,
  updateTeamMemberRoleApi,
  updateTeamSettingsApi,
} from "@/lib/api/team";

test("Team API helpers build clean routes without duplicate /api/v1", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string }> = [];

  configureApiAuth({
    getAccessToken: () => "test-team-token",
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
    return new Response(JSON.stringify({ id: "item-1" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  try {
    await fetchTeamDashboard({ teamId: "team-1", search: "Alice" });
    await updateTeamSettingsApi("Core AI", "team-1");
    await createTeamInvitationApi({ email: "b@example.com", role: "member" }, "team-1");
    await resendTeamInvitationApi("inv-1", "team-1");
    await revokeTeamInvitationApi("inv-1", "team-1");
    await acceptTeamInvitationByTokenApi("tok-1234567890123456");
    await rejectTeamInvitationByTokenApi("tok-1234567890123456");
    await updateTeamMemberRoleApi("mem-1", "admin", "team-1");
    await removeTeamMemberApi("mem-1", "team-1");

    assert.equal(captured.length, 9);
    for (const req of captured) {
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"));
    }

    const dashUrl = new URL(captured[0].url);
    assert.equal(dashUrl.pathname, "/api/v1/team");
    assert.equal(dashUrl.searchParams.get("team_id"), "team-1");
    assert.equal(dashUrl.searchParams.get("search"), "Alice");
    assert.equal(captured[1].method, "PATCH");
    assert.equal(captured[2].method, "POST");
    assert.equal(
      new URL(captured[3].url).pathname,
      "/api/v1/team/invitations/inv-1/resend"
    );
    assert.equal(
      new URL(captured[4].url).pathname,
      "/api/v1/team/invitations/inv-1/revoke"
    );
    assert.equal(
      new URL(captured[5].url).pathname,
      "/api/v1/team/invitations/accept"
    );
    assert.equal(
      new URL(captured[6].url).pathname,
      "/api/v1/team/invitations/reject"
    );
    assert.equal(captured[7].method, "PATCH");
    assert.equal(captured[8].method, "DELETE");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
