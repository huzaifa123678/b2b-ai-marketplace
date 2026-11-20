import type {
  AdminBuyerRecord,
  AdminDashboardResponse,
  AdminSupplierRecord,
  BuyerDashboardResponse,
  BuyerProfile,
  BuyerProfileUpdatePayload,
  BuyerRegisterPayload,
  LoginPayload,
  SupplierDashboardResponse,
  SupplierProfile,
  SupplierProfileUpdatePayload,
  SupplierRegisterPayload,
  TokenResponse,
  UserSummary,
} from "../types/auth";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api/v1";

const TOKEN_STORAGE_KEY = "nexusb2b_access_token";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors in restricted environments
  }
}

function extractErrorMessage(body: unknown, fallback: string): string {
  if (!body || typeof body !== "object") {
    return fallback;
  }
  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === "string") {
    return detail;
  }
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => {
        if (item && typeof item === "object") {
          const loc = Array.isArray((item as { loc?: unknown[] }).loc)
            ? (item as { loc: unknown[] }).loc.slice(-1)[0]
            : "";
          const msg = (item as { msg?: string }).msg || "Invalid value";
          return loc ? `${String(loc)}: ${msg}` : msg;
        }
        return String(item);
      })
      .join(" | ");
  }
  return fallback;
}

async function apiRequest<T>(
  path: string,
  options: RequestInit & { auth?: boolean } = {}
): Promise<T> {
  const { auth = false, headers = {}, ...rest } = options;
  const finalHeaders: Record<string, string> = {
    "Content-Type": "application/json",
    ...(headers as Record<string, string>),
  };

  if (auth) {
    const token = getStoredToken();
    if (token) {
      finalHeaders.Authorization = `Bearer ${token}`;
    }
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...rest,
      headers: finalHeaders,
    });
  } catch {
    throw new ApiError(
      "Unable to reach the server. Please verify the backend API is running.",
      0
    );
  }

  let data: unknown = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await response.json();
  }

  if (!response.ok) {
    const message = extractErrorMessage(
      data,
      `Request failed with status ${response.status}`
    );
    throw new ApiError(message, response.status);
  }

  return data as T;
}

export const api = {
  health: () => apiRequest<{ status: string; database: string }>("/health"),

  registerBuyer: (payload: BuyerRegisterPayload) =>
    apiRequest<TokenResponse>("/auth/register/buyer", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  registerSupplier: (payload: SupplierRegisterPayload) =>
    apiRequest<TokenResponse>("/auth/register/supplier", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  login: (payload: LoginPayload) =>
    apiRequest<TokenResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  logout: () =>
    apiRequest<{ message: string }>("/auth/logout", {
      method: "POST",
      auth: true,
    }),

  getMe: () =>
    apiRequest<UserSummary>("/auth/me", {
      method: "GET",
      auth: true,
    }),

  getBuyerDashboard: () =>
    apiRequest<BuyerDashboardResponse>("/buyer/dashboard", {
      method: "GET",
      auth: true,
    }),

  getBuyerProfile: () =>
    apiRequest<BuyerProfile>("/buyer/profile", {
      method: "GET",
      auth: true,
    }),

  updateBuyerProfile: (payload: BuyerProfileUpdatePayload) =>
    apiRequest<BuyerProfile>("/buyer/profile", {
      method: "PUT",
      auth: true,
      body: JSON.stringify(payload),
    }),

  getSupplierDashboard: () =>
    apiRequest<SupplierDashboardResponse>("/supplier/dashboard", {
      method: "GET",
      auth: true,
    }),

  getSupplierProfile: () =>
    apiRequest<SupplierProfile>("/supplier/profile", {
      method: "GET",
      auth: true,
    }),

  updateSupplierProfile: (payload: SupplierProfileUpdatePayload) =>
    apiRequest<SupplierProfile>("/supplier/profile", {
      method: "PUT",
      auth: true,
      body: JSON.stringify(payload),
    }),

  getAdminDashboard: () =>
    apiRequest<AdminDashboardResponse>("/admin/dashboard", {
      method: "GET",
      auth: true,
    }),

  getAdminBuyers: (search?: string) => {
    const query = search ? `?search=${encodeURIComponent(search)}` : "";
    return apiRequest<AdminBuyerRecord[]>(`/admin/buyers${query}`, {
      method: "GET",
      auth: true,
    });
  },

  getAdminSuppliers: (search?: string) => {
    const query = search ? `?search=${encodeURIComponent(search)}` : "";
    return apiRequest<AdminSupplierRecord[]>(`/admin/suppliers${query}`, {
      method: "GET",
      auth: true,
    });
  },
};
