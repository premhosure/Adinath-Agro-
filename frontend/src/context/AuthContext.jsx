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

  const refreshUser = useCallback(async () => {
    const me = await apiRequest("/api/auth/me");
    setUser(me);
    return me;
  }, []);

  const login = useCallback(async (usernameOrEmail, password, rememberDevice = false) => {
    const data = await apiRequest("/api/auth/login", {
      method: "POST",
      auth: false,
      body: {
        username_or_email: usernameOrEmail,
        password,
        remember_device: Boolean(rememberDevice),
      },
    });
    if (data?.mfa_required) {
      return {
        mfaRequired: true,
        mfaToken: data.mfa_token,
        mfaMethods: data.mfa_methods || ["totp", "recovery_code"],
        rememberDevice: Boolean(data.remember_device ?? rememberDevice),
      };
    }
    setAuthTokens(data.access_token, data.refresh_token, Boolean(rememberDevice));
    setUser(data.user);
    return { mfaRequired: false, user: data.user };
  }, []);

  const verifyTotpLogin = useCallback(
    async ({ mfaToken, code, useRecoveryCode = false, rememberDevice = false }) => {
      const data = await apiRequest("/api/auth/login/verify-totp", {
        method: "POST",
        auth: false,
        body: {
          mfa_token: mfaToken,
          code,
          use_recovery_code: Boolean(useRecoveryCode),
          remember_device: Boolean(rememberDevice),
        },
      });
      setAuthTokens(data.access_token, data.refresh_token, Boolean(rememberDevice));
      setUser(data.user);
      return data.user;
    },
    []
  );

  const setupInitialOwner = useCallback(async (payload, { autoSignIn = false } = {}) => {
    const data = await apiRequest("/api/auth/setup", {
      method: "POST",
      auth: false,
      body: payload,
    });
    if (autoSignIn) {
      setAuthTokens(data.access_token, data.refresh_token, false);
      setUser(data.user);
    } else if (data?.access_token) {
      // Redirect cleanly to login after setup by closing the temporary bootstrap session
      try {
        await apiRequest("/api/auth/logout", {
          method: "POST",
          auth: false,
          headers: { Authorization: `Bearer ${data.access_token}` },
          body: { refresh_token: data.refresh_token },
          retryOn401: false,
        });
      } catch {
        // Ignore cleanup failure
      }
      clearAuthTokens();
      setUser(null);
    }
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
        verifyTotpLogin,
        setupInitialOwner,
        refreshUser,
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
