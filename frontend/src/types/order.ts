export type OrderStatus =
  | "CONFIRMED"
  | "PROCESSING"
  | "SHIPPED"
  | "DELIVERED"
  | "CANCELLED";

export type ReservationStatus = "RESERVED" | "RELEASED" | "NOT_APPLICABLE";

export interface OrderCreatePayload {
  delivery_city?: string | null;
  delivery_address?: string | null;
  buyer_notes?: string | null;
}

export interface OrderCancelPayload {
  reason?: string | null;
}

export interface OrderProcessingPayload {
  note?: string | null;
}

export interface OrderShipPayload {
  carrier_name: string;
  tracking_number: string;
  shipment_notes?: string | null;
}

export interface OrderDeliverPayload {
  note?: string | null;
}

export interface OrderStatusEvent {
  id: string;
  from_status: OrderStatus | null;
  to_status: OrderStatus;
  actor_role: "BUYER" | "SUPPLIER" | "SYSTEM";
  note: string | null;
  carrier_name: string | null;
  tracking_number: string | null;
  created_at: string;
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
  buyer_phone?: string | null;
  supplier_id: string;
  supplier_company_name: string;
  supplier_city: string | null;
  supplier_phone?: string | null;
  supplier_contact_email?: string | null;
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
  processing_at?: string | null;
  shipped_at?: string | null;
  delivered_at?: string | null;
  carrier_name?: string | null;
  tracking_number?: string | null;
  shipment_notes?: string | null;
  cancelled_at: string | null;
  cancelled_by_role: "BUYER" | "SUPPLIER" | null;
  cancellation_reason: string | null;
  status_history?: OrderStatusEvent[];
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
