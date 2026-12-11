import { NextRequest, NextResponse } from "next/server";
import {
  REFRESH_COOKIE_NAME,
  clearRefreshCookie,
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

  const refreshToken = req.cookies.get(REFRESH_COOKIE_NAME)?.value;
  if (!refreshToken) {
    return NextResponse.json(
      { authenticated: false },
      { status: 200 }
    );
  }

  let backendRes: Response;
  try {
    backendRes = await fetch(`${getBackendApiBaseUrl()}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
      cache: "no-store",
    });
  } catch {
    return NextResponse.json(
      { detail: "Unable to reach RAIHA backend service." },
      { status: 503 }
    );
  }

  const data = await backendRes.json().catch(() => ({
    detail: "Unexpected refresh response.",
  }));

  if (!backendRes.ok) {
    const failed = NextResponse.json(data, { status: backendRes.status });
    if (backendRes.status === 401 || backendRes.status === 403) {
      clearRefreshCookie(req, failed);
    }
    return failed;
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
