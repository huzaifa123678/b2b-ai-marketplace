export type UserRole = "BUYER" | "SUPPLIER" | "ADMIN";

export interface UserSummary {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_at: string;
  user: UserSummary;
}

export interface BuyerRegisterPayload {
  email: string;
  password: string;
  full_name: string;
  company_name: string;
  industry?: string;
  phone?: string;
  city?: string;
  country?: string;
}

export interface SupplierRegisterPayload {
  email: string;
  password: string;
  full_name: string;
  company_name: string;
  business_type?: string;
  registration_number?: string;
  phone?: string;
  city?: string;
  country?: string;
  description?: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface BuyerProfile {
  id: string;
  user_id: string;
  full_name: string;
  email: string;
  company_name: string;
  industry: string | null;
  phone: string | null;
  website: string | null;
  tax_id: string | null;
  address: string | null;
  city: string | null;
  country: string | null;
  procurement_notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface BuyerProfileUpdatePayload {
  full_name?: string;
  company_name?: string;
  industry?: string | null;
  phone?: string | null;
  website?: string | null;
  tax_id?: string | null;
  address?: string | null;
  city?: string | null;
  country?: string | null;
  procurement_notes?: string | null;
}

export interface OrderStatusBucket {
  status: string;
  count: number;
}

export interface MonthlyOrderTrendPoint {
  month: string;
  label: string;
  order_count: number;
  order_value_pkr: string;
}

export interface BuyerDashboardRFQItem {
  id: string;
  rfq_number: string;
  product_name_snapshot: string;
  requested_quantity: number;
  unit_of_measure_snapshot: string;
  status: string;
  quotation_count: number;
  created_at: string;
}

export interface BuyerDashboardQuotationItem {
  id: string;
  quotation_number: string;
  rfq_id: string;
  rfq_number: string;
  supplier_company_name: string;
  product_name_snapshot: string;
  quoted_quantity: number;
  total_price_pkr: string;
  delivery_lead_time_days: number;
  status: string;
  created_at: string;
}

export interface BuyerDashboardOrderItem {
  id: string;
  order_number: string;
  product_name_snapshot: string;
  supplier_company_name: string;
  ordered_quantity: number;
  unit_of_measure_snapshot: string;
  total_price_pkr: string;
  status: string;
  carrier_name?: string | null;
  tracking_number?: string | null;
  created_at: string;
  updated_at: string;
}

export interface BuyerDashboardResponse {
  user_id: string;
  full_name: string;
  email: string;
  role: UserRole;
  profile: BuyerProfile;
  metrics: {
    profile_completion_percent: number;
    available_suppliers_count: number;
    total_placed_orders: number;
    pending_orders: number;
    completed_orders: number;
    received_quotations: number;
    total_rfqs?: number;
    active_rfqs?: number;
    orders_in_progress?: number;
    delivered_orders?: number;
    cancelled_orders?: number;
    total_order_value_pkr?: string;
  };
  recent_rfqs?: BuyerDashboardRFQItem[];
  recent_quotations?: BuyerDashboardQuotationItem[];
  recent_orders?: BuyerDashboardOrderItem[];
  order_status_distribution?: OrderStatusBucket[];
  monthly_order_trends?: MonthlyOrderTrendPoint[];
}

export interface SupplierProfile {
  id: string;
  user_id: string;
  full_name: string;
  email: string;
  company_name: string;
  business_type: string | null;
  registration_number: string | null;
  tax_id: string | null;
  description: string | null;
  phone: string | null;
  contact_email: string | null;
  website: string | null;
  address: string | null;
  city: string | null;
  country: string | null;
  verification_status: string;
  created_at: string;
  updated_at: string;
}

export interface SupplierProfileUpdatePayload {
  full_name?: string;
  company_name?: string;
  business_type?: string | null;
  registration_number?: string | null;
  tax_id?: string | null;
  description?: string | null;
  phone?: string | null;
  contact_email?: string | null;
  website?: string | null;
  address?: string | null;
  city?: string | null;
  country?: string | null;
}

export interface SupplierDashboardProductItem {
  id: string;
  name: string;
  sku: string | null;
  is_active: boolean;
  is_admin_suspended: boolean;
  base_price_pkr: string;
  available_quantity: number;
  reserved_quantity: number;
  low_stock_threshold: number;
  is_low_stock: boolean;
}

export interface SupplierDashboardRFQItem {
  id: string;
  rfq_number: string;
  buyer_company_name: string;
  product_name_snapshot: string;
  requested_quantity: number;
  unit_of_measure_snapshot: string;
  delivery_city: string | null;
  status: string;
  has_submitted_quotation: boolean;
  created_at: string;
}

export interface SupplierDashboardQuotationItem {
  id: string;
  quotation_number: string;
  rfq_id: string;
  rfq_number: string;
  buyer_company_name: string;
  product_name_snapshot: string;
  quoted_quantity: number;
  total_price_pkr: string;
  delivery_lead_time_days: number;
  status: string;
  created_at: string;
}

export interface SupplierDashboardOrderItem {
  id: string;
  order_number: string;
  buyer_company_name: string;
  product_name_snapshot: string;
  ordered_quantity: number;
  unit_of_measure_snapshot: string;
  total_price_pkr: string;
  status: string;
  carrier_name?: string | null;
  tracking_number?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SupplierDashboardResponse {
  user_id: string;
  full_name: string;
  email: string;
  role: UserRole;
  profile: SupplierProfile;
  metrics: {
    profile_completion_percent: number;
    verification_status: string;
    registered_buyers_count: number;
    total_listed_products: number;
    pending_quotations: number;
    total_received_orders: number;
    active_listings_count?: number;
    available_inventory_units?: number;
    reserved_inventory_units?: number;
    low_stock_products_count?: number;
    rfqs_received_count?: number;
    pending_rfqs_count?: number;
    quotations_submitted_count?: number;
    quotations_accepted_count?: number;
    orders_requiring_action?: number;
    delivered_orders?: number;
    cancelled_orders?: number;
    confirmed_order_value_pkr?: string;
  };
  recent_products?: SupplierDashboardProductItem[];
  low_stock_alerts?: SupplierDashboardProductItem[];
  rfq_opportunities?: SupplierDashboardRFQItem[];
  recent_quotations?: SupplierDashboardQuotationItem[];
  recent_orders?: SupplierDashboardOrderItem[];
  order_status_distribution?: OrderStatusBucket[];
  monthly_order_trends?: MonthlyOrderTrendPoint[];
}

export interface AdminBuyerRecord {
  user_id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  company_name: string | null;
  industry: string | null;
  phone: string | null;
  city: string | null;
  country: string | null;
  created_at: string;
  last_login_at: string | null;
}

export interface AdminSupplierRecord {
  user_id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  company_name: string | null;
  business_type: string | null;
  registration_number: string | null;
  verification_status: string | null;
  phone: string | null;
  city: string | null;
  country: string | null;
  created_at: string;
  last_login_at: string | null;
}

export interface AdminDashboardResponse {
  metrics: {
    total_users: number;
    total_buyers: number;
    total_suppliers: number;
    total_admins: number;
    active_users: number;
    pending_supplier_verifications: number;
  };
  buyers: AdminBuyerRecord[];
  suppliers: AdminSupplierRecord[];
}
