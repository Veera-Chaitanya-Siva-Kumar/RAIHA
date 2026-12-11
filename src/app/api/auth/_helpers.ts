import { NextRequest, NextResponse } from "next/server";

export const REFRESH_COOKIE_NAME = "raiha_refresh_token";

export function getBackendApiBaseUrl(): string {
  return (
    process.env.API_BASE_URL ??
    process.env.NEXT_PUBLIC_API_BASE_URL ??
    "http://127.0.0.1:8000/api/v1"
  ).replace(/\/+$/, "");
}

export function verifyCsrfRequest(req: NextRequest): boolean {
  const xRequestedWith = req.headers.get("x-requested-with");
  if (xRequestedWith !== "XMLHttpRequest") {
    return false;
  }

  const origin = req.headers.get("origin");
  const host = req.headers.get("host");
  if (origin && host) {
    try {
      const originHost = new URL(origin).host;
      if (originHost !== host) {
        return false;
      }
    } catch {
      return false;
    }
  }
  return true;
}

function isHttpsRequest(req: NextRequest): boolean {
  const proto = req.headers.get("x-forwarded-proto");
  if (proto) {
    return proto.split(",")[0].trim().toLowerCase() === "https";
  }
  return req.nextUrl.protocol === "https:";
}

export function setRefreshCookie(
  req: NextRequest,
  response: NextResponse,
  refreshToken: string
): void {
  response.cookies.set({
    name: REFRESH_COOKIE_NAME,
    value: refreshToken,
    httpOnly: true,
    sameSite: "lax",
    secure: isHttpsRequest(req),
    path: "/",
    maxAge: 60 * 60 * 24 * 7,
  });
}

export function clearRefreshCookie(
  req: NextRequest,
  response: NextResponse
): void {
  response.cookies.set({
    name: REFRESH_COOKIE_NAME,
    value: "",
    httpOnly: true,
    sameSite: "lax",
    secure: isHttpsRequest(req),
    path: "/",
    maxAge: 0,
  });
}
