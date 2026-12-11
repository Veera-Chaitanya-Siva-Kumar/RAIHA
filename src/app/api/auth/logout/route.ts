import { NextRequest, NextResponse } from "next/server";
import {
  REFRESH_COOKIE_NAME,
  clearRefreshCookie,
  getBackendApiBaseUrl,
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
  const authHeader = req.headers.get("authorization");

  if (refreshToken && authHeader) {
    await fetch(`${getBackendApiBaseUrl()}/auth/logout`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: authHeader,
      },
      body: JSON.stringify({ refresh_token: refreshToken }),
      cache: "no-store",
    }).catch(() => undefined);
  }

  const response = NextResponse.json(
    { message: "Logged out successfully." },
    { status: 200 }
  );
  clearRefreshCookie(req, response);
  return response;
}
