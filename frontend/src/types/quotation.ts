export type QuotationStatus =
  | "PENDING"
  | "ACCEPTED"
  | "REJECTED"
  | "WITHDRAWN"
  | "EXPIRED";

export interface QuotationCreatePayload {
  quoted_quantity: number;
  unit_price_pkr: string;
  delivery_lead_time_days: number;
  valid_until?: string | null;
  supplier_notes?: string | null;
}

export interface QuotationDecisionPayload {
  reason?: string | null;
}

export interface QuotationDetail {
  id: string;
  quotation_number: string;
  rfq_id: string;
  rfq_number: string;
  buyer_id: string;
  buyer_company_name: string;
  buyer_city: string | null;
  supplier_id: string;
  supplier_company_name: string;
  supplier_city: string | null;
  product_id: string;
  product_name_snapshot: string;
  product_sku_snapshot: string | null;
  unit_of_measure_snapshot: string;
  quoted_quantity: number;
  unit_price_pkr: string;
  total_price_pkr: string;
  currency: string;
  delivery_lead_time_days: number;
  valid_until: string | null;
  supplier_notes: string | null;
  status: QuotationStatus;
  is_expired: boolean;
  decision_reason: string | null;
  accepted_at: string | null;
  rejected_at: string | null;
  is_catalog_backed?: boolean | null;
  order_id?: string | null;
  order_number?: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedQuotationResponse {
  items: QuotationDetail[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}
