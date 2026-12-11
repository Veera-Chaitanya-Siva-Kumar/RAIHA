import { apiFetch } from "./client";
import type {
  RagAnswerRequestPayload,
  RagAnswerResponse,
} from "./types";

export async function askRagQuestion(
  payload: RagAnswerRequestPayload,
  signal?: AbortSignal
): Promise<RagAnswerResponse> {
  return apiFetch<RagAnswerResponse>("/ai/rag/answer", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}
