import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  api,
  getStoredToken,
  setStoredToken,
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

  const refreshUser = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      const currentUser = await api.getMe();
      setUser(currentUser);
    } catch {
      setStoredToken(null);
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  useEffect(() => {
    const handleUnauthorized = () => {
      setStoredToken(null);
      setUser(null);
    };
    window.addEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
    };
  }, []);

  const login = useCallback(async (payload: LoginPayload) => {
    const response = await api.login(payload);
    setStoredToken(response.access_token);
    setUser(response.user);
    return response.user;
  }, []);

  const registerBuyer = useCallback(async (payload: BuyerRegisterPayload) => {
    const response = await api.registerBuyer(payload);
    setStoredToken(response.access_token);
    setUser(response.user);
    return response.user;
  }, []);

  const registerSupplier = useCallback(
    async (payload: SupplierRegisterPayload) => {
      const response = await api.registerSupplier(payload);
      setStoredToken(response.access_token);
      setUser(response.user);
      return response.user;
    },
    []
  );

  const logout = useCallback(async () => {
    try {
      if (getStoredToken()) {
        await api.logout();
      }
    } catch {
      // Clear local session even if token already expired
    } finally {
      setStoredToken(null);
      setUser(null);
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
