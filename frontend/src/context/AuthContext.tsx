import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ApiError,
  api,
  getStoredToken,
  setStoredToken,
  TOKEN_STORAGE_KEY,
  UNAUTHORIZED_EVENT,
} from "../lib/api";
import type {
  BuyerRegisterPayload,
  LoginPayload,
  SupplierRegisterPayload,
  UserRole,
  UserSummary,
} from "../types/auth";

interface AuthContextValue {
  user: UserSummary | null;
  loading: boolean;
  isAuthenticated: boolean;
  login: (payload: LoginPayload) => Promise<UserSummary>;
  registerBuyer: (payload: BuyerRegisterPayload) => Promise<UserSummary>;
  registerSupplier: (payload: SupplierRegisterPayload) => Promise<UserSummary>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function getDashboardPathForRole(role: UserRole): string {
  switch (role) {
    case "BUYER":
      return "/buyer/dashboard";
    case "SUPPLIER":
      return "/supplier/dashboard";
    case "ADMIN":
      return "/admin/dashboard";
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserSummary | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  // Tracks the token bound to the currently active React session so stale async responses cannot overwrite it.
  const activeTokenRef = useRef<string | null>(getStoredToken());

  const refreshUser = useCallback(async () => {
    const requestToken = getStoredToken();
    activeTokenRef.current = requestToken;
    if (!requestToken) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      const currentUser = await api.getMe();
      if (getStoredToken() !== requestToken) {
        return;
      }
      setUser(currentUser);
    } catch (err) {
      if (getStoredToken() !== requestToken) {
        return;
      }
      // Clear local session only on authentication rejection (401) or deactivated account on /auth/me (403).
      // Preserve token on ordinary transient network outages (status === 0).
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setStoredToken(null);
        activeTokenRef.current = null;
        setUser(null);
      } else if (!(err instanceof ApiError)) {
        setStoredToken(null);
        activeTokenRef.current = null;
        setUser(null);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  useEffect(() => {
    const handleUnauthorized = (event: Event) => {
      const detail = (event as CustomEvent<{ token?: string }>).detail;
      const failedToken = detail?.token ?? null;
      const currentToken = getStoredToken();
      // Never allow an outdated session's 401 event to wipe a newer valid token.
      if (failedToken && currentToken && currentToken !== failedToken) {
        return;
      }
      if (
        failedToken &&
        activeTokenRef.current &&
        activeTokenRef.current !== failedToken &&
        currentToken === activeTokenRef.current
      ) {
        return;
      }
      setStoredToken(null);
      activeTokenRef.current = null;
      setUser(null);
    };

    const handleStorage = (event: StorageEvent) => {
      if (event.key !== null && event.key !== TOKEN_STORAGE_KEY) {
        return;
      }
      // Always reconcile against the current live localStorage value rather than
      // stale event.newValue so queued removal events cannot overwrite a newer login.
      const liveToken = getStoredToken();
      if (!liveToken) {
        if (activeTokenRef.current !== null) {
          activeTokenRef.current = null;
          setUser(null);
        }
        return;
      }
      if (liveToken !== activeTokenRef.current) {
        activeTokenRef.current = liveToken;
        void refreshUser();
      }
    };

    window.addEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
      window.removeEventListener("storage", handleStorage);
    };
  }, [refreshUser]);

  const login = useCallback(async (payload: LoginPayload) => {
    const response = await api.login(payload);
    setStoredToken(response.access_token);
    activeTokenRef.current = response.access_token;
    setUser(response.user);
    return response.user;
  }, []);

  const registerBuyer = useCallback(async (payload: BuyerRegisterPayload) => {
    const response = await api.registerBuyer(payload);
    setStoredToken(response.access_token);
    activeTokenRef.current = response.access_token;
    setUser(response.user);
    return response.user;
  }, []);

  const registerSupplier = useCallback(
    async (payload: SupplierRegisterPayload) => {
      const response = await api.registerSupplier(payload);
      setStoredToken(response.access_token);
      activeTokenRef.current = response.access_token;
      setUser(response.user);
      return response.user;
    },
    []
  );

  const logout = useCallback(async () => {
    const logoutToken = getStoredToken();
    // Immediately clear local state only for this exact token so a subsequent login
    // is never wiped when a delayed logout network request finishes later.
    if (!logoutToken || getStoredToken() === logoutToken) {
      setStoredToken(null);
      if (activeTokenRef.current === logoutToken) {
        activeTokenRef.current = null;
        setUser(null);
      }
    }
    if (!logoutToken) {
      return;
    }
    try {
      await api.logout(logoutToken);
    } catch {
      // Local session for logoutToken is already cleared even if backend revocation fails
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      loading,
      isAuthenticated: Boolean(user),
      login,
      registerBuyer,
      registerSupplier,
      logout,
      refreshUser,
    }),
    [user, loading, login, registerBuyer, registerSupplier, logout, refreshUser]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
