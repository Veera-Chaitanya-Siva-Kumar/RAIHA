"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  fetchCurrentUser,
  loginWithCookieSession,
  logoutCookieSession,
  refreshCookieSession,
  registerAccount,
} from "@/lib/api/auth";
import { configureApiAuth } from "@/lib/api/client";
import type {
  ApiUser,
  LoginPayload,
  RegisterPayload,
} from "@/lib/api/types";

interface AuthContextValue {
  user: ApiUser | null;
  accessToken: string | null;
  isAuthenticated: boolean;
  isInitializing: boolean;
  login: (payload: LoginPayload) => Promise<ApiUser>;
  register: (payload: RegisterPayload) => Promise<ApiUser>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<ApiUser | null>(null);
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [isInitializing, setIsInitializing] = useState(true);

  const tokenRef = useRef<string | null>(null);
  const expiryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearSessionState = useCallback(() => {
    tokenRef.current = null;
    setAccessToken(null);
    setUser(null);
    if (expiryTimerRef.current) {
      clearTimeout(expiryTimerRef.current);
      expiryTimerRef.current = null;
    }
  }, []);

  const refreshAccessToken = useCallback(async (): Promise<string | null> => {
    try {
      const session = await refreshCookieSession();
      if (!session) {
        clearSessionState();
        return null;
      }
      tokenRef.current = session.access_token;
      setAccessToken(session.access_token);
      setUser(session.user);
      return session.access_token;
    } catch {
      return null;
    }
  }, [clearSessionState]);

  // Wire centralized API client to read in-memory token and single-flight refresh
  useEffect(() => {
    configureApiAuth({
      getAccessToken: () => tokenRef.current,
      refreshAccessToken,
      onSessionExpired: clearSessionState,
    });
  }, [refreshAccessToken, clearSessionState]);

  // Silent refresh on initial mount to restore session from HttpOnly cookie
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const session = await refreshCookieSession();
        if (active && session) {
          tokenRef.current = session.access_token;
          setAccessToken(session.access_token);
          setUser(session.user);
        }
      } catch {
        // Backend unreachable or unauthenticated — fall through to login redirect
      } finally {
        if (active) setIsInitializing(false);
      }
    })();

    return () => {
      active = false;
    };
  }, []);

  // Proactive background access-token refresh slightly before expiration
  useEffect(() => {
    if (!accessToken) return;
    if (expiryTimerRef.current) clearTimeout(expiryTimerRef.current);
    // Refresh 2 minutes before default 30m expiry (28m)
    expiryTimerRef.current = setTimeout(() => {
      void refreshAccessToken();
    }, 28 * 60 * 1000);

    return () => {
      if (expiryTimerRef.current) {
        clearTimeout(expiryTimerRef.current);
        expiryTimerRef.current = null;
      }
    };
  }, [accessToken, refreshAccessToken]);

  const login = useCallback(async (payload: LoginPayload): Promise<ApiUser> => {
    const session = await loginWithCookieSession(payload);
    tokenRef.current = session.access_token;
    setAccessToken(session.access_token);
    setUser(session.user);
    return session.user;
  }, []);

  const register = useCallback(
    async (payload: RegisterPayload): Promise<ApiUser> => {
      await registerAccount(payload);
      const session = await loginWithCookieSession({
        email: payload.email,
        password: payload.password,
      });
      tokenRef.current = session.access_token;
      setAccessToken(session.access_token);
      setUser(session.user);
      return session.user;
    },
    []
  );

  const logout = useCallback(async () => {
    const current = tokenRef.current;
    clearSessionState();
    await logoutCookieSession(current);
  }, [clearSessionState]);

  const refreshUser = useCallback(async () => {
    const profile = await fetchCurrentUser();
    setUser(profile);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        accessToken,
        isAuthenticated: Boolean(user && accessToken),
        isInitializing,
        login,
        register,
        logout,
        refreshUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
