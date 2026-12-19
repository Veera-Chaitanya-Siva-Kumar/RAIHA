"use client";

import React, { useMemo, useState } from "react";
import { AlertCircle, Check, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { useApp } from "@/context/AppContext";
import type {
  AgentToolKey,
  AgentType,
  ApiAgent,
  ApiAgentCreatePayload,
  ApiAgentTemplate,
  ApiAgentToolDefinition,
  ApiAgentUpdatePayload,
  ApiAiModelSummary,
  ApiAiProviderSummary,
} from "@/lib/api/types";
import type { ProjectItem } from "@/types";

const AGENT_TYPE_OPTIONS: { value: AgentType; label: string }[] = [
  { value: "general", label: "General Assistant" },
  { value: "researcher", label: "Document Researcher" },
  { value: "coder", label: "Code Assistant" },
  { value: "summarizer", label: "Summarizer" },
  { value: "analysis", label: "Analysis" },
  { value: "triage", label: "Triage" },
  { value: "report", label: "Report Generator" },
];

interface AgentConfigModalProps {
  open: boolean;
  onClose: () => void;
  editingAgent: ApiAgent | null;
  initialTemplate: ApiAgentTemplate | null;
  templates: ApiAgentTemplate[];
  tools: ApiAgentToolDefinition[];
  providers: ApiAiProviderSummary[];
  models: ApiAiModelSummary[];
  projects: ProjectItem[];
  onSaveCreate: (payload: ApiAgentCreatePayload) => Promise<void>;
  onSaveUpdate: (agentId: string, payload: ApiAgentUpdatePayload) => Promise<void>;
}

type FormBodyProps = Omit<AgentConfigModalProps, "open">;

function AgentConfigFormBody({
  onClose,
  editingAgent,
  initialTemplate,
  templates,
  tools,
  providers,
  models,
  projects,
  onSaveCreate,
  onSaveUpdate,
}: FormBodyProps) {
  const { userPreferences } = useApp();
  const [name, setName] = useState(
    editingAgent?.name ?? initialTemplate?.name ?? ""
  );
  const [description, setDescription] = useState(
    editingAgent?.description ?? initialTemplate?.description ?? ""
  );
  const [agentType, setAgentType] = useState<AgentType>(
    ((editingAgent?.agent_type ?? initialTemplate?.agent_type ?? "general") as AgentType)
  );
  const [systemPrompt, setSystemPrompt] = useState(
    editingAgent?.system_prompt ??
      initialTemplate?.system_prompt ??
      "You are RAIHA Enterprise Assistant. Provide accurate, well-structured Markdown answers."
  );
  const [provider, setProvider] = useState<string>(editingAgent?.provider ?? "");
  const [model, setModel] = useState<string>(editingAgent?.model ?? "");
  const [temperature, setTemperature] = useState<string>(
    String(editingAgent?.temperature ?? initialTemplate?.temperature ?? 0.3)
  );
  const [maxTokens, setMaxTokens] = useState<string>(
    String(
      editingAgent?.max_output_tokens ?? initialTemplate?.max_output_tokens ?? 2048
    )
  );
  const [projectId, setProjectId] = useState<string>(
    editingAgent?.project_id ?? ""
  );
  const [enabledTools, setEnabledTools] = useState<AgentToolKey[]>(
    editingAgent?.enabled_tools ?? initialTemplate?.enabled_tools ?? []
  );
  const [isEnabled, setIsEnabled] = useState<boolean>(
    editingAgent?.is_enabled ?? true
  );
  const [templateKey, setTemplateKey] = useState<string | null>(
    editingAgent?.template_key ?? initialTemplate?.template_key ?? null
  );
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const filteredModels = useMemo(() => {
    if (!provider) return models;
    return models.filter(
      (m) => m.provider.toLowerCase() === provider.toLowerCase()
    );
  }, [models, provider]);

  function applyTemplate(tpl: ApiAgentTemplate) {
    setName((prev) => (prev.trim() ? prev : tpl.name));
    setDescription(tpl.description);
    setAgentType(tpl.agent_type);
    setSystemPrompt(tpl.system_prompt);
    setEnabledTools(tpl.enabled_tools);
    setTemperature(String(tpl.temperature));
    setMaxTokens(String(tpl.max_output_tokens));
    setTemplateKey(tpl.template_key);
    setError(null);
  }

  function handleProviderChange(nextProvider: string) {
    setProvider(nextProvider);
    if (nextProvider && model) {
      const selectedModel = models.find((m) => m.logical_id === model);
      if (
        selectedModel &&
        selectedModel.provider.toLowerCase() !== nextProvider.toLowerCase()
      ) {
        setModel("");
      }
    }
  }

  function handleModelChange(nextModel: string) {
    setModel(nextModel);
    if (nextModel) {
      const matched = models.find((m) => m.logical_id === nextModel);
      if (matched) {
        setProvider(matched.provider);
      }
    }
  }

  function toggleTool(toolKey: AgentToolKey) {
    setEnabledTools((prev) =>
      prev.includes(toolKey)
        ? prev.filter((item) => item !== toolKey)
        : [...prev, toolKey]
    );
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const cleanedName = name.trim();
    const cleanedPrompt = systemPrompt.trim();
    const parsedTemp = Number(temperature);
    const parsedTokens = Number.parseInt(maxTokens, 10);

    if (!cleanedName) {
      setError("Agent name is required.");
      return;
    }
    if (!cleanedPrompt) {
      setError("Instructions / system prompt is required.");
      return;
    }
    if (Number.isNaN(parsedTemp) || parsedTemp < 0 || parsedTemp > 2) {
      setError("Temperature must be between 0.0 and 2.0.");
      return;
    }
    if (Number.isNaN(parsedTokens) || parsedTokens < 64 || parsedTokens > 32768) {
      setError("Max output tokens must be between 64 and 32768.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      if (editingAgent) {
        await onSaveUpdate(editingAgent.id, {
          name: cleanedName,
          description: description.trim() || null,
          agent_type: agentType,
          system_prompt: cleanedPrompt,
          provider: provider || null,
          model: model || null,
          temperature: parsedTemp,
          max_output_tokens: parsedTokens,
          enabled_tools: enabledTools,
          is_enabled: isEnabled,
          project_id: projectId || null,
        });
      } else {
        await onSaveCreate({
          name: cleanedName,
          description: description.trim() || null,
          agent_type: agentType,
          system_prompt: cleanedPrompt,
          provider: provider || null,
          model: model || null,
          temperature: parsedTemp,
          max_output_tokens: parsedTokens,
          enabled_tools: enabledTools,
          is_enabled: isEnabled,
          project_id: projectId || null,
          template_key: templateKey,
        });
      }
      onClose();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to save agent configuration."
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4 max-h-[78vh] overflow-y-auto pr-1">
      {!editingAgent && templates.length > 0 && (
        <div>
          <label className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
            <Sparkles className="h-3.5 w-3.5 text-[var(--text-muted)]" />
            Quick-start Template
          </label>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {templates.map((tpl) => {
              const active = templateKey === tpl.template_key;
              return (
                <button
                  key={tpl.template_key}
                  type="button"
                  onClick={() => applyTemplate(tpl)}
                  className={`rounded-lg border px-2.5 py-2 text-left text-xs transition-colors cursor-pointer ${
                    active
                      ? "border-[var(--text-primary)] bg-[var(--bg-surface)] text-[var(--text-primary)]"
                      : "border-[var(--border-default)] bg-[var(--bg-recessed)] text-[var(--text-secondary)] hover:border-[var(--text-muted)]"
                  }`}
                >
                  <p className="font-medium truncate">{tpl.name}</p>
                  <p className="mt-0.5 text-[10px] text-[var(--text-muted)] truncate">
                    {tpl.enabled_tools.length > 0
                      ? tpl.enabled_tools.join(", ")
                      : "Pure LLM"}
                  </p>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400"
        >
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="agent-name-input"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Agent Name *
          </label>
          <input
            id="agent-name-input"
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={120}
            placeholder="e.g. Enterprise Policy Researcher"
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--text-primary)] focus:outline-none"
          />
        </div>

        <div>
          <label
            htmlFor="agent-type-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Agent Type
          </label>
          <select
            id="agent-type-select"
            value={agentType}
            onChange={(e) => setAgentType(e.target.value as AgentType)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          >
            {AGENT_TYPE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div>
        <label
          htmlFor="agent-desc-input"
          className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
        >
          Description
        </label>
        <input
          id="agent-desc-input"
          type="text"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          maxLength={1000}
          placeholder="Brief description of what this agent handles..."
          className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--text-primary)] focus:outline-none"
        />
      </div>

      <div>
        <label
          htmlFor="agent-prompt-input"
          className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
        >
          Instructions / System Prompt *
        </label>
        <textarea
          id="agent-prompt-input"
          value={systemPrompt}
          onChange={(e) => setSystemPrompt(e.target.value)}
          rows={4}
          maxLength={20000}
          placeholder="Define the agent's behavior, tone, formatting rules, and boundaries..."
          className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--text-primary)] focus:outline-none"
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="agent-provider-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            AI Provider
          </label>
          <select
            id="agent-provider-select"
            value={provider}
            onChange={(e) => handleProviderChange(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          >
            <option value="">
              {userPreferences?.preferred_ai_provider
                ? `Settings Default (${userPreferences.preferred_ai_provider})`
                : "Runtime Default (Auto)"}
            </option>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name} {p.configured ? "(Configured)" : "(Unconfigured)"}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="agent-model-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            AI Model
          </label>
          <select
            id="agent-model-select"
            value={model}
            onChange={(e) => handleModelChange(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          >
            <option value="">
              {userPreferences?.preferred_ai_model
                ? `Settings Default (${userPreferences.preferred_ai_model})`
                : "Provider Default Model"}
            </option>
            {filteredModels.map((m) => (
              <option key={m.logical_id} value={m.logical_id}>
                {m.display_name} ({m.provider})
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <label
            htmlFor="agent-project-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Associated Project
          </label>
          <select
            id="agent-project-select"
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          >
            <option value="">None (All Authorized Docs)</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="agent-temp-input"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Temperature (0.0 – 2.0)
          </label>
          <input
            id="agent-temp-input"
            type="number"
            min={0}
            max={2}
            step={0.1}
            value={temperature}
            onChange={(e) => setTemperature(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          />
        </div>

        <div>
          <label
            htmlFor="agent-tokens-input"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Max Output Tokens
          </label>
          <input
            id="agent-tokens-input"
            type="number"
            min={64}
            max={32768}
            step={64}
            value={maxTokens}
            onChange={(e) => setMaxTokens(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          />
        </div>
      </div>

      <div>
        <span className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]">
          Safe Capability & Tool Configuration
        </span>
        <div className="space-y-2">
          {tools.map((tool) => {
            const checked = enabledTools.includes(tool.key);
            return (
              <button
                key={tool.key}
                type="button"
                onClick={() => toggleTool(tool.key)}
                className={`flex w-full items-start gap-2.5 rounded-lg border px-3 py-2 text-left transition-colors cursor-pointer ${
                  checked
                    ? "border-[var(--text-primary)] bg-[var(--bg-surface)]"
                    : "border-[var(--border-default)] bg-[var(--bg-recessed)] hover:border-[var(--text-muted)]"
                }`}
              >
                <span
                  className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                    checked
                      ? "border-[var(--text-primary)] bg-[var(--text-primary)] text-[var(--bg-canvas)]"
                      : "border-[var(--border-default)] bg-[var(--bg-card)]"
                  }`}
                >
                  {checked && <Check className="h-3 w-3" />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-xs font-medium text-[var(--text-primary)]">
                    {tool.name}
                  </span>
                  <span className="block text-[11px] text-[var(--text-muted)]">
                    {tool.description}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      </div>

      <label className="flex items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] px-3 py-2.5 cursor-pointer">
        <div>
          <span className="block text-xs font-medium text-[var(--text-primary)]">
            Agent Enabled
          </span>
          <span className="block text-[11px] text-[var(--text-muted)]">
            Disabled agents remain saved but cannot accept new execution tasks.
          </span>
        </div>
        <input
          type="checkbox"
          checked={isEnabled}
          onChange={(e) => setIsEnabled(e.target.checked)}
          className="h-4 w-4 accent-[var(--text-primary)] cursor-pointer"
        />
      </label>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border-divider)] pt-3">
        <Button type="button" variant="ghost" size="sm" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" size="sm" disabled={submitting}>
          {submitting
            ? "Saving..."
            : editingAgent
            ? "Save Changes"
            : "Create Agent"}
        </Button>
      </div>
    </form>
  );
}

export function AgentConfigModal({
  open,
  onClose,
  editingAgent,
  initialTemplate,
  ...rest
}: AgentConfigModalProps) {
  const modalKey = `${editingAgent?.id ?? "new"}-${initialTemplate?.template_key ?? "blank"}-${open ? "open" : "closed"}`;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={editingAgent ? `Configure ${editingAgent.name}` : "Create AI Agent"}
      subtitle={
        editingAgent
          ? "Update agent instructions, AI Core provider/model routing, and safe document tools."
          : "Configure a new RAIHA agent or initialize from a built-in enterprise template."
      }
      maxWidthClass="max-w-2xl"
    >
      <AgentConfigFormBody
        key={modalKey}
        onClose={onClose}
        editingAgent={editingAgent}
        initialTemplate={initialTemplate}
        {...rest}
      />
    </Modal>
  );
}
