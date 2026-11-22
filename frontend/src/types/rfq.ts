export type RFQStatus =
  | "OPEN"
  | "QUOTED"
  | "ACCEPTED"
  | "DECLINED"
  | "CANCELLED"
  | "EXPIRED";

export interface RFQCreatePayload {
  product_id: string;
  requested_quantity: number;
  target_unit_price_pkr?: string | null;
  requirements: string;
  delivery_city?: string | null;
  delivery_address?: string | null;
  required_delivery_date?: string | null;
  invited_supplier_ids?: string[] | null;
}

export interface RFQStatusActionPayload {
  reason?: string | null;
}

export interface RFQDetail {
  id: string;
  rfq_number: string;
  buyer_id: string;
  buyer_company_name: string;
  buyer_city: string | null;
  supplier_id: string;
  supplier_company_name: string;
  supplier_city: string | null;
  eligible_supplier_ids?: string[];
  can_decline?: boolean | null;
  has_active_quotation?: boolean | null;
  product_id: string;
  product_name_snapshot: string;
  product_sku_snapshot: string | null;
  unit_of_measure_snapshot: string;
  requested_quantity: number;
  target_unit_price_pkr: string | null;
  currency: string;
  requirements: string;
  delivery_city: string | null;
  delivery_address: string | null;
  required_delivery_date: string | null;
  status: RFQStatus;
  status_reason: string | null;
  closed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedRFQResponse {
  items: RFQDetail[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}
