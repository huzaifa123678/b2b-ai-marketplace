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
import type {
  AdminCatalogOverview,
  Category,
  PaginatedProductsResponse,
  PriceCalculationResponse,
  PricingTierInput,
  ProductCreatePayload,
  ProductDetail,
  ProductImage,
  ProductUpdatePayload,
  PublicSupplierStorefront,
  PublicSupplierSummary,
  SupplierInventoryDashboard,
} from "../types/marketplace";
import type {
  OrderCancelPayload,
  OrderCreatePayload,
  OrderDeliverPayload,
  OrderDetail,
  OrderProcessingPayload,
  OrderShipPayload,
  PaginatedOrderResponse,
} from "../types/order";
import type {
  PaginatedQuotationResponse,
  QuotationCreatePayload,
  QuotationDecisionPayload,
  QuotationDetail,
} from "../types/quotation";
import type {
  PaginatedRFQResponse,
  RFQCreatePayload,
  RFQDetail,
  RFQStatusActionPayload,
} from "../types/rfq";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api/v1";

export function resolveMediaUrl(relativeOrAbsoluteUrl: string): string {
  if (/^https?:\/\//i.test(relativeOrAbsoluteUrl)) {
    return relativeOrAbsoluteUrl;
  }
  try {
    const origin = new URL(API_BASE_URL).origin;
    return `${origin}${relativeOrAbsoluteUrl}`;
  } catch {
    return relativeOrAbsoluteUrl;
  }
}

export const UNAUTHORIZED_EVENT = "nexusb2b:unauthorized";

export const TOKEN_STORAGE_KEY = "nexusb2b_access_token";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

let scopedRequestSignal: AbortSignal | undefined;

/**
 * Bind an AbortSignal synchronously for the duration of an API call invocation
 * so read methods receive cancellation signals without altering existing
 * single-argument call signatures.
 */
export function withRequestSignal<T>(
  signal: AbortSignal,
  fn: () => Promise<T>
): Promise<T> {
  const previous = scopedRequestSignal;
  scopedRequestSignal = signal;
  try {
    return fn();
  } finally {
    scopedRequestSignal = previous;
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

/**
 * Invalidate the active session ONLY if the 401 response belongs to the currently stored token.
 * Prevents a delayed 401 from an older session from logging out a newer valid session.
 */
export function invalidateSessionIfTokenMatches(
  requestToken: string | null
): void {
  if (!requestToken) {
    return;
  }
  const currentToken = getStoredToken();
  if (currentToken !== requestToken) {
    return;
  }
  setStoredToken(null);
  if (typeof window !== "undefined") {
    window.dispatchEvent(
      new CustomEvent<{ token: string }>(UNAUTHORIZED_EVENT, {
        detail: { token: requestToken },
      })
    );
  }
}

/**
 * Shared security-aware binary fetch for protected image/file endpoints.
 * Enforces identical Bearer attachment and race-safe HTTP 401 session invalidation
 * without clearing sessions on HTTP 403, 404, or ordinary network failures.
 */
export async function fetchAuthenticatedBlob(
  path: string,
  signal?: AbortSignal
): Promise<Blob> {
  const requestToken = getStoredToken();
  const headers: Record<string, string> = {};
  if (requestToken) {
    headers.Authorization = `Bearer ${requestToken}`;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { headers, signal });
  } catch {
    throw new ApiError(
      "Unable to reach the server. Please verify the backend API is running.",
      0
    );
  }

  if (!response.ok) {
    if (response.status === 401) {
      invalidateSessionIfTokenMatches(requestToken);
    }
    throw new ApiError(
      `Resource request failed with status ${response.status}`,
      response.status
    );
  }

  return response.blob();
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

interface ApiRequestOptions extends RequestInit {
  auth?: boolean;
  isFormData?: boolean;
  explicitToken?: string | null;
  skipUnauthorizedEvent?: boolean;
}

export interface PaginatedDirectoryResponse<T> {
  items: T[];
  total: number;
}

async function apiRequestWithHeaders<T>(
  path: string,
  options: ApiRequestOptions = {}
): Promise<{ data: T; headers: Headers }> {
  const {
    auth = false,
    isFormData = false,
    explicitToken,
    skipUnauthorizedEvent = false,
    headers = {},
    signal = scopedRequestSignal,
    ...rest
  } = options;
  const finalHeaders: Record<string, string> = {
    ...(isFormData ? {} : { "Content-Type": "application/json" }),
    ...(headers as Record<string, string>),
  };

  if (signal?.aborted) {
    throw new DOMException("The operation was aborted.", "AbortError");
  }

  let requestToken: string | null = null;
  if (auth) {
    requestToken =
      explicitToken !== undefined ? explicitToken : getStoredToken();
    if (requestToken) {
      finalHeaders.Authorization = `Bearer ${requestToken}`;
    }
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...rest,
      signal,
      headers: finalHeaders,
    });
  } catch (err) {
    if (signal?.aborted || isAbortError(err)) {
      throw err instanceof Error
        ? err
        : new DOMException("The operation was aborted.", "AbortError");
    }
    throw new ApiError(
      "Unable to reach the server. Please verify the backend API is running.",
      0
    );
  }

  if (signal?.aborted) {
    void response.body?.cancel?.().catch(() => undefined);
    throw new DOMException("The operation was aborted.", "AbortError");
  }

  // Handle HTTP 401 IMMEDIATELY from response status before reading/parsing the body
  // so slow, malformed, or hanging error bodies never delay session invalidation.
  if (auth && response.status === 401 && !skipUnauthorizedEvent) {
    invalidateSessionIfTokenMatches(requestToken);
  }

  if (response.status === 204) {
    return { data: undefined as T, headers: response.headers };
  }

  let data: unknown = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    if (signal?.aborted) {
      void response.body?.cancel?.().catch(() => undefined);
      throw new DOMException("The operation was aborted.", "AbortError");
    }
    try {
      if (signal) {
        data = await new Promise<unknown>((resolve, reject) => {
          const onAbort = () => {
            void response.body?.cancel?.().catch(() => undefined);
            reject(new DOMException("The operation was aborted.", "AbortError"));
          };
          if (signal.aborted) {
            onAbort();
            return;
          }
          signal.addEventListener("abort", onAbort, { once: true });
          response.json().then(
            (parsed) => {
              signal.removeEventListener("abort", onAbort);
              resolve(parsed);
            },
            (parseErr) => {
              signal.removeEventListener("abort", onAbort);
              if (signal.aborted) {
                onAbort();
              } else {
                reject(parseErr);
              }
            }
          );
        });
      } else {
        data = await response.json();
      }
    } catch (err) {
      if (signal?.aborted || isAbortError(err)) {
        throw err instanceof Error
          ? err
          : new DOMException("The operation was aborted.", "AbortError");
      }
      data = null;
    }
  }

  if (!response.ok) {
    const message = extractErrorMessage(
      data,
      `Request failed with status ${response.status}`
    );
    throw new ApiError(message, response.status);
  }

  return { data: data as T, headers: response.headers };
}

async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {}
): Promise<T> {
  const { data } = await apiRequestWithHeaders<T>(path, options);
  return data;
}

function toQueryString(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      sp.set(key, String(value).trim());
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export const api = {
  health: () => apiRequest<{ status: string; database: string }>("/health"),

  // Auth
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

  logout: (explicitToken?: string) =>
    apiRequest<{ message: string }>("/auth/logout", {
      method: "POST",
      auth: true,
      explicitToken,
      skipUnauthorizedEvent: true,
    }),

  getMe: () =>
    apiRequest<UserSummary>("/auth/me", {
      method: "GET",
      auth: true,
    }),

  // Buyer profile & dashboard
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

  // Supplier profile & dashboard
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

  // Categories
  getCategories: () =>
    apiRequest<Category[]>("/categories", {
      method: "GET",
      auth: true,
    }),

  // Supplier products, pricing, inventory & images
  getSupplierProducts: (params?: {
    q?: string;
    status_filter?: string;
    stock_status?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedProductsResponse>(
      `/supplier/products${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  getSupplierProduct: (productId: string) =>
    apiRequest<ProductDetail>(`/supplier/products/${productId}`, {
      method: "GET",
      auth: true,
    }),

  createSupplierProduct: (payload: ProductCreatePayload) =>
    apiRequest<ProductDetail>("/supplier/products", {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload),
    }),

  updateSupplierProduct: (productId: string, payload: ProductUpdatePayload) =>
    apiRequest<ProductDetail>(`/supplier/products/${productId}`, {
      method: "PUT",
      auth: true,
      body: JSON.stringify(payload),
    }),

  deactivateSupplierProduct: (productId: string) =>
    apiRequest<ProductDetail>(`/supplier/products/${productId}`, {
      method: "DELETE",
      auth: true,
    }),

  setProductPricingTiers: (productId: string, tiers: PricingTierInput[]) =>
    apiRequest<ProductDetail>(`/supplier/products/${productId}/pricing-tiers`, {
      method: "PUT",
      auth: true,
      body: JSON.stringify({ tiers }),
    }),

  updateProductInventory: (
    productId: string,
    payload: { available_quantity: number; low_stock_threshold?: number }
  ) =>
    apiRequest<ProductDetail>(`/supplier/products/${productId}/inventory`, {
      method: "PUT",
      auth: true,
      body: JSON.stringify(payload),
    }),

  getSupplierInventory: (stock_status?: string) =>
    apiRequest<SupplierInventoryDashboard>(
      `/supplier/inventory${toQueryString({ stock_status })}`,
      { method: "GET", auth: true }
    ),

  uploadProductImage: (productId: string, file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiRequest<ProductImage>(`/supplier/products/${productId}/images`, {
      method: "POST",
      auth: true,
      isFormData: true,
      body: formData,
    });
  },

  deleteProductImage: (productId: string, imageId: string) =>
    apiRequest<void>(`/supplier/products/${productId}/images/${imageId}`, {
      method: "DELETE",
      auth: true,
    }),

  // Buyer Marketplace Catalog, Detail, Bulk Pricing & Storefronts
  browseMarketplaceProducts: (params?: {
    q?: string;
    category_id?: string;
    subcategory_id?: string;
    supplier_id?: string;
    min_price?: string;
    max_price?: string;
    sort_by?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedProductsResponse>(
      `/marketplace/products${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  getMarketplaceProduct: (productId: string) =>
    apiRequest<ProductDetail>(`/marketplace/products/${productId}`, {
      method: "GET",
      auth: true,
    }),

  calculateBulkPrice: (productId: string, quantity: number) =>
    apiRequest<PriceCalculationResponse>(
      `/marketplace/products/${productId}/calculate-price`,
      {
        method: "POST",
        auth: true,
        body: JSON.stringify({ quantity }),
      }
    ),

  getMarketplaceSuppliers: () =>
    apiRequest<PublicSupplierSummary[]>("/marketplace/suppliers", {
      method: "GET",
      auth: true,
    }),

  getSupplierStorefront: (supplierId: string) =>
    apiRequest<PublicSupplierStorefront>(`/marketplace/suppliers/${supplierId}`, {
      method: "GET",
      auth: true,
    }),

  // Admin
  getAdminDashboard: () =>
    apiRequest<AdminDashboardResponse>("/admin/dashboard", {
      method: "GET",
      auth: true,
    }),

  getAdminBuyers: (search?: string) =>
    apiRequest<AdminBuyerRecord[]>(`/admin/buyers${toQueryString({ search })}`, {
      method: "GET",
      auth: true,
    }),

  getAdminBuyersPage: async (params?: {
    search?: string;
    limit?: number;
    offset?: number;
  }): Promise<PaginatedDirectoryResponse<AdminBuyerRecord>> => {
    const { data, headers } = await apiRequestWithHeaders<AdminBuyerRecord[]>(
      `/admin/buyers${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    );
    const headerTotal = Number(headers.get("X-Total-Count"));
    const total = Number.isFinite(headerTotal) && headerTotal >= 0 ? headerTotal : data.length;
    return { items: data, total };
  },

  getAdminSuppliers: (search?: string) =>
    apiRequest<AdminSupplierRecord[]>(
      `/admin/suppliers${toQueryString({ search })}`,
      { method: "GET", auth: true }
    ),

  getAdminSuppliersPage: async (params?: {
    search?: string;
    limit?: number;
    offset?: number;
  }): Promise<PaginatedDirectoryResponse<AdminSupplierRecord>> => {
    const { data, headers } = await apiRequestWithHeaders<AdminSupplierRecord[]>(
      `/admin/suppliers${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    );
    const headerTotal = Number(headers.get("X-Total-Count"));
    const total = Number.isFinite(headerTotal) && headerTotal >= 0 ? headerTotal : data.length;
    return { items: data, total };
  },

  getAdminProducts: (params?: {
    q?: string;
    category_id?: string;
    supplier_id?: string;
    status_filter?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<AdminCatalogOverview>(
      `/admin/products${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  adminToggleProductStatus: (
    productId: string,
    is_suspended: boolean,
    reason?: string | null
  ) =>
    apiRequest<ProductDetail>(`/admin/products/${productId}/status`, {
      method: "PATCH",
      auth: true,
      body: JSON.stringify({ is_suspended, reason: reason ?? null }),
    }),

  getAdminCategories: () =>
    apiRequest<Category[]>("/admin/categories", {
      method: "GET",
      auth: true,
    }),

  createAdminCategory: (payload: {
    name: string;
    parent_id?: string | null;
    description?: string | null;
  }) =>
    apiRequest<Category>("/admin/categories", {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload),
    }),

  updateAdminCategory: (
    categoryId: string,
    payload: { name?: string; description?: string | null; is_active?: boolean }
  ) =>
    apiRequest<Category>(`/admin/categories/${categoryId}`, {
      method: "PUT",
      auth: true,
      body: JSON.stringify(payload),
    }),

  // Stage 3A: RFQs (Buyer, Supplier & Admin)
  createBuyerRfq: (payload: RFQCreatePayload) =>
    apiRequest<RFQDetail>("/buyer/rfqs", {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload),
    }),

  getBuyerRfqs: (params?: {
    status?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedRFQResponse>(
      `/buyer/rfqs${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  getBuyerRfq: (rfqId: string) =>
    apiRequest<RFQDetail>(`/buyer/rfqs/${rfqId}`, {
      method: "GET",
      auth: true,
    }),

  cancelBuyerRfq: (rfqId: string, payload?: RFQStatusActionPayload) =>
    apiRequest<RFQDetail>(`/buyer/rfqs/${rfqId}/cancel`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  inviteSuppliersToRfq: (rfqId: string, supplier_ids: string[]) =>
    apiRequest<RFQDetail>(`/buyer/rfqs/${rfqId}/invite-suppliers`, {
      method: "POST",
      auth: true,
      body: JSON.stringify({ supplier_ids }),
    }),

  getSupplierRfqs: (params?: {
    status?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedRFQResponse>(
      `/supplier/rfqs${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  getSupplierRfq: (rfqId: string) =>
    apiRequest<RFQDetail>(`/supplier/rfqs/${rfqId}`, {
      method: "GET",
      auth: true,
    }),

  declineSupplierRfq: (rfqId: string, payload?: RFQStatusActionPayload) =>
    apiRequest<RFQDetail>(`/supplier/rfqs/${rfqId}/decline`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  getAdminRfqs: (params?: {
    status?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedRFQResponse>(
      `/admin/rfqs${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  // Stage 3B: Supplier Quotations & Buyer Decisions
  submitSupplierQuotation: (rfqId: string, payload: QuotationCreatePayload) =>
    apiRequest<QuotationDetail>(`/supplier/rfqs/${rfqId}/quotations`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload),
    }),

  getSupplierQuotations: (params?: {
    status?: string;
    rfq_id?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedQuotationResponse>(
      `/supplier/quotations${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  getSupplierQuotation: (quotationId: string) =>
    apiRequest<QuotationDetail>(`/supplier/quotations/${quotationId}`, {
      method: "GET",
      auth: true,
    }),

  getBuyerQuotations: (params?: {
    status?: string;
    rfq_id?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedQuotationResponse>(
      `/buyer/quotations${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  getBuyerQuotation: (quotationId: string) =>
    apiRequest<QuotationDetail>(`/buyer/quotations/${quotationId}`, {
      method: "GET",
      auth: true,
    }),

  acceptBuyerQuotation: (
    quotationId: string,
    payload?: QuotationDecisionPayload
  ) =>
    apiRequest<QuotationDetail>(`/buyer/quotations/${quotationId}/accept`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  rejectBuyerQuotation: (
    quotationId: string,
    payload?: QuotationDecisionPayload
  ) =>
    apiRequest<QuotationDetail>(`/buyer/quotations/${quotationId}/reject`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  getAdminQuotations: (params?: {
    status?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedQuotationResponse>(
      `/admin/quotations${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),

  // Stage 3C: Bulk Orders & Atomic Inventory Reservation
  placeBuyerOrder: (
    quotationId: string,
    payload?: OrderCreatePayload,
    idempotencyKey?: string
  ) =>
    apiRequest<OrderDetail>(`/buyer/quotations/${quotationId}/orders`, {
      method: "POST",
      auth: true,
      headers: idempotencyKey
        ? { "Idempotency-Key": idempotencyKey }
        : undefined,
      body: JSON.stringify(payload || {}),
    }),

  getBuyerOrders: (
    params?: {
      status?: string;
      q?: string;
      page?: number;
      page_size?: number;
    },
    requestOptions?: { signal?: AbortSignal }
  ) =>
    apiRequest<PaginatedOrderResponse>(
      `/buyer/orders${toQueryString(params || {})}`,
      {
        method: "GET",
        auth: true,
        signal: requestOptions?.signal ?? scopedRequestSignal,
      }
    ),

  getBuyerOrder: (orderId: string, requestOptions?: { signal?: AbortSignal }) =>
    apiRequest<OrderDetail>(`/buyer/orders/${orderId}`, {
      method: "GET",
      auth: true,
      signal: requestOptions?.signal ?? scopedRequestSignal,
    }),

  cancelBuyerOrder: (orderId: string, payload?: OrderCancelPayload) =>
    apiRequest<OrderDetail>(`/buyer/orders/${orderId}/cancel`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  getSupplierOrders: (
    params?: {
      status?: string;
      q?: string;
      page?: number;
      page_size?: number;
    },
    requestOptions?: { signal?: AbortSignal }
  ) =>
    apiRequest<PaginatedOrderResponse>(
      `/supplier/orders${toQueryString(params || {})}`,
      {
        method: "GET",
        auth: true,
        signal: requestOptions?.signal ?? scopedRequestSignal,
      }
    ),

  getSupplierOrder: (
    orderId: string,
    requestOptions?: { signal?: AbortSignal }
  ) =>
    apiRequest<OrderDetail>(`/supplier/orders/${orderId}`, {
      method: "GET",
      auth: true,
      signal: requestOptions?.signal ?? scopedRequestSignal,
    }),

  processSupplierOrder: (orderId: string, payload?: OrderProcessingPayload) =>
    apiRequest<OrderDetail>(`/supplier/orders/${orderId}/process`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  shipSupplierOrder: (orderId: string, payload: OrderShipPayload) =>
    apiRequest<OrderDetail>(`/supplier/orders/${orderId}/ship`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload),
    }),

  deliverSupplierOrder: (orderId: string, payload?: OrderDeliverPayload) =>
    apiRequest<OrderDetail>(`/supplier/orders/${orderId}/deliver`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  cancelSupplierOrder: (orderId: string, payload?: OrderCancelPayload) =>
    apiRequest<OrderDetail>(`/supplier/orders/${orderId}/cancel`, {
      method: "POST",
      auth: true,
      body: JSON.stringify(payload || {}),
    }),

  getAdminOrders: (params?: {
    status?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PaginatedOrderResponse>(
      `/admin/orders${toQueryString(params || {})}`,
      { method: "GET", auth: true }
    ),
};
