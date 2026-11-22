export type OrderStatus = "CONFIRMED" | "CANCELLED";

export type ReservationStatus = "RESERVED" | "RELEASED" | "NOT_APPLICABLE";

export interface OrderCreatePayload {
  delivery_city?: string | null;
  delivery_address?: string | null;
  buyer_notes?: string | null;
}

export interface OrderCancelPayload {
  reason?: string | null;
}

export interface OrderDetail {
  id: string;
  order_number: string;
  quotation_id: string;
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
  inventory_record_id: string | null;
  product_name_snapshot: string;
  product_sku_snapshot: string | null;
  unit_of_measure_snapshot: string;
  ordered_quantity: number;
  unit_price_pkr: string;
  total_price_pkr: string;
  currency: string;
  delivery_lead_time_days: number;
  delivery_city: string | null;
  delivery_address: string | null;
  buyer_notes: string | null;
  reserved_quantity: number;
  reservation_status: ReservationStatus;
  reserved_at: string | null;
  reservation_released_at: string | null;
  status: OrderStatus;
  confirmed_at: string;
  cancelled_at: string | null;
  cancelled_by_role: "BUYER" | "SUPPLIER" | null;
  cancellation_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedOrderResponse {
  items: OrderDetail[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}
