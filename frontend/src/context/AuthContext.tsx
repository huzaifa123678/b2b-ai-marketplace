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
  isAbortError,
  setStoredToken,
  TOKEN_STORAGE_KEY,
  UNAUTHORIZED_EVENT,
  withRequestSignal,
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
  sessionKey: string;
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
  const [loading, setLoading] = useState<boolean>(() => Boolean(getStoredToken()));
  const [sessionEpoch, setSessionEpoch] = useState(0);
  // Tracks the token bound to the currently active React session so stale async responses cannot overwrite it.
  const activeTokenRef = useRef<string | null>(getStoredToken());
  const meControllerRef = useRef<AbortController | null>(null);
  const refreshRequestIdRef = useRef(0);

  const refreshUser = useCallback(async () => {
    meControllerRef.current?.abort();
    const requestId = ++refreshRequestIdRef.current;
    const requestToken = getStoredToken();
    activeTokenRef.current = requestToken;
    if (!requestToken) {
      meControllerRef.current = null;
      setUser(null);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    meControllerRef.current = controller;
    try {
      const currentUser = await withRequestSignal(controller.signal, () => api.getMe());
      if (
        refreshRequestIdRef.current !== requestId ||
        controller.signal.aborted ||
        getStoredToken() !== requestToken
      ) {
        return;
      }
      setUser(currentUser);
      setLoading(false);
    } catch (err) {
      if (
        refreshRequestIdRef.current !== requestId ||
        controller.signal.aborted ||
        isAbortError(err) ||
        getStoredToken() !== requestToken
      ) {
        return;
      }
      // Clear local session only on authentication rejection (401) or deactivated account on /auth/me (403).
      // Preserve token on ordinary transient network outages (status === 0).
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setStoredToken(null);
        activeTokenRef.current = null;
        setSessionEpoch((prev) => prev + 1);
        setUser(null);
      } else if (!(err instanceof ApiError)) {
        setStoredToken(null);
        activeTokenRef.current = null;
        setSessionEpoch((prev) => prev + 1);
        setUser(null);
      }
      setLoading(false);
    } finally {
      if (meControllerRef.current === controller) {
        meControllerRef.current = null;
      }
    }
  }, []);

  useEffect(() => {
    void refreshUser();
    return () => {
      meControllerRef.current?.abort();
      meControllerRef.current = null;
    };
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
      meControllerRef.current?.abort();
      meControllerRef.current = null;
      refreshRequestIdRef.current += 1;
      setStoredToken(null);
      activeTokenRef.current = null;
      setSessionEpoch((prev) => prev + 1);
      setUser(null);
      setLoading(false);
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
          meControllerRef.current?.abort();
          meControllerRef.current = null;
          refreshRequestIdRef.current += 1;
          activeTokenRef.current = null;
          setSessionEpoch((prev) => prev + 1);
          setUser(null);
          setLoading(false);
        }
        return;
      }
      if (liveToken !== activeTokenRef.current) {
        // Immediately drop previous-account state and mark session verifying so protected views
        // unmount, cancel in-flight reads, and never expose prior-account data during transition.
        meControllerRef.current?.abort();
        meControllerRef.current = null;
        activeTokenRef.current = liveToken;
        setSessionEpoch((prev) => prev + 1);
        setUser(null);
        setLoading(true);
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

  const applyAuthenticatedSession = useCallback(
    (token: string, nextUser: UserSummary) => {
      meControllerRef.current?.abort();
      meControllerRef.current = null;
      refreshRequestIdRef.current += 1;
      setStoredToken(token);
      activeTokenRef.current = token;
      setSessionEpoch((prev) => prev + 1);
      setUser(nextUser);
      setLoading(false);
      return nextUser;
    },
    []
  );

  const login = useCallback(
    async (payload: LoginPayload) => {
      const response = await api.login(payload);
      return applyAuthenticatedSession(response.access_token, response.user);
    },
    [applyAuthenticatedSession]
  );

  const registerBuyer = useCallback(
    async (payload: BuyerRegisterPayload) => {
      const response = await api.registerBuyer(payload);
      return applyAuthenticatedSession(response.access_token, response.user);
    },
    [applyAuthenticatedSession]
  );

  const registerSupplier = useCallback(
    async (payload: SupplierRegisterPayload) => {
      const response = await api.registerSupplier(payload);
      return applyAuthenticatedSession(response.access_token, response.user);
    },
    [applyAuthenticatedSession]
  );

  const logout = useCallback(async () => {
    const logoutToken = getStoredToken();
    // Immediately clear local state only for this exact token so a subsequent login
    // is never wiped when a delayed logout network request finishes later.
    if (!logoutToken || getStoredToken() === logoutToken) {
      setStoredToken(null);
      if (activeTokenRef.current === logoutToken) {
        meControllerRef.current?.abort();
        meControllerRef.current = null;
        refreshRequestIdRef.current += 1;
        activeTokenRef.current = null;
        setSessionEpoch((prev) => prev + 1);
        setUser(null);
        setLoading(false);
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

  const sessionKey = `${user?.id ?? "anonymous"}:${sessionEpoch}`;

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      loading,
      isAuthenticated: Boolean(user),
      sessionKey,
      login,
      registerBuyer,
      registerSupplier,
      logout,
      refreshUser,
    }),
    [user, loading, sessionKey, login, registerBuyer, registerSupplier, logout, refreshUser]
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
