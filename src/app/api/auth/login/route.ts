import { NextRequest, NextResponse } from "next/server";
import {
  getBackendApiBaseUrl,
  setRefreshCookie,
  verifyCsrfRequest,
} from "@/app/api/auth/_helpers";

export async function POST(req: NextRequest) {
  if (!verifyCsrfRequest(req)) {
    return NextResponse.json(
      { detail: "Invalid request origin or missing CSRF header." },
      { status: 403 }
    );
  }

  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json(
      { detail: "Invalid JSON payload." },
      { status: 400 }
    );
  }

  let backendRes: Response;
  try {
    backendRes = await fetch(`${getBackendApiBaseUrl()}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    return NextResponse.json(
      { detail: "Unable to reach RAIHA backend service." },
      { status: 503 }
    );
  }

  const data = await backendRes.json().catch(() => ({
    detail: "Unexpected authentication response.",
  }));

  if (!backendRes.ok) {
    return NextResponse.json(data, { status: backendRes.status });
  }

  const { refresh_token, ...safePayload } = data as {
    refresh_token?: string;
    access_token: string;
    token_type: string;
    expires_in: number;
    user: unknown;
  };

  const response = NextResponse.json(safePayload, { status: 200 });
  if (refresh_token) {
    setRefreshCookie(req, response, refresh_token);
  }
  return response;
}
