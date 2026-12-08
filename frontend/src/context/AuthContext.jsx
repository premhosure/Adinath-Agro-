import { createContext, useCallback, useContext, useEffect, useState } from "react";
import {
  AUTH_EXPIRED_EVENT,
  apiRequest,
  clearAuthTokens,
  getAccessToken,
  getRefreshToken,
  setAuthTokens,
} from "../api/client";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  const loadSession = useCallback(async () => {
    const hasToken = Boolean(getAccessToken() || getRefreshToken());
    if (!hasToken) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      const me = await apiRequest("/api/auth/me");
      setUser(me);
    } catch {
      clearAuthTokens();
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSession();
  }, [loadSession]);

  useEffect(() => {
    function handleAuthExpired() {
      clearAuthTokens();
      setUser(null);
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
  }, []);

  const login = useCallback(async (usernameOrEmail, password) => {
    const data = await apiRequest("/api/auth/login", {
      method: "POST",
      auth: false,
      body: { username_or_email: usernameOrEmail, password },
    });
    setAuthTokens(data.access_token, data.refresh_token);
    setUser(data.user);
    return data.user;
  }, []);

  const setupInitialOwner = useCallback(async (payload) => {
    const data = await apiRequest("/api/auth/setup", {
      method: "POST",
      auth: false,
      body: payload,
    });
    setAuthTokens(data.access_token, data.refresh_token);
    setUser(data.user);
    return data.user;
  }, []);

  const logout = useCallback(async () => {
    const refreshToken = getRefreshToken();
    try {
      if (getAccessToken()) {
        await apiRequest("/api/auth/logout", {
          method: "POST",
          body: { refresh_token: refreshToken },
          retryOn401: false,
        });
      }
    } catch {
      // Clear local session regardless of server response during logout.
    } finally {
      clearAuthTokens();
      setUser(null);
    }
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        isAuthenticated: Boolean(user),
        login,
        setupInitialOwner,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }
  return ctx;
}
