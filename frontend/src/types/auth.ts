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
  };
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
  };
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
