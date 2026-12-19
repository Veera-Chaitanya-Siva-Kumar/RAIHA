import test from "node:test";
import assert from "node:assert/strict";

import type { ApiUserPreferences } from "@/lib/api/types";
import { shouldEmitNotification } from "@/lib/notifications/notificationPreferences";

const BASE_PREFS: ApiUserPreferences = {
  id: "pref-1",
  user_id: "user-1",
  preferred_ai_provider: "gemini",
  preferred_ai_model: "gemini-3.6-flash",
  theme_preference: "dark",
  in_app_notifications_enabled: true,
  document_status_alerts: true,
  agent_completion_alerts: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

test("shouldEmitNotification enforces master toggle and category toggles", () => {
  assert.equal(shouldEmitNotification(null, "general"), true);
  assert.equal(shouldEmitNotification(BASE_PREFS, "general"), true);
  assert.equal(shouldEmitNotification(BASE_PREFS, "document_status"), true);
  assert.equal(shouldEmitNotification(BASE_PREFS, "agent_report_completion"), true);

  // Master toggle off suppresses all categories
  const masterOff: ApiUserPreferences = {
    ...BASE_PREFS,
    in_app_notifications_enabled: false,
  };
  assert.equal(shouldEmitNotification(masterOff, "general"), false);
  assert.equal(shouldEmitNotification(masterOff, "document_status"), false);
  assert.equal(shouldEmitNotification(masterOff, "agent_report_completion"), false);

  // Document alerts disabled suppresses only document_status
  const docsOff: ApiUserPreferences = {
    ...BASE_PREFS,
    document_status_alerts: false,
  };
  assert.equal(shouldEmitNotification(docsOff, "general"), true);
  assert.equal(shouldEmitNotification(docsOff, "document_status"), false);
  assert.equal(shouldEmitNotification(docsOff, "agent_report_completion"), true);

  // Agent/Report alerts disabled suppresses only agent_report_completion
  const agentOff: ApiUserPreferences = {
    ...BASE_PREFS,
    agent_completion_alerts: false,
  };
  assert.equal(shouldEmitNotification(agentOff, "general"), true);
  assert.equal(shouldEmitNotification(agentOff, "document_status"), true);
  assert.equal(shouldEmitNotification(agentOff, "agent_report_completion"), false);
});
