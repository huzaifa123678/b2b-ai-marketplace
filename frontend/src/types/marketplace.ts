export interface Subcategory {
  id: string;
  name: string;
  slug: string;
  parent_id: string | null;
  description: string | null;
  is_active: boolean;
}

export interface Category {
  id: string;
  name: string;
  slug: string;
  parent_id: string | null;
  description: string | null;
  is_active: boolean;
  subcategories: Subcategory[];
}

export interface PricingTierInput {
  min_quantity: number;
  max_quantity: number | null;
  unit_price_pkr: string;
}

export interface PricingTier {
  id: string;
  min_quantity: number;
  max_quantity: number | null;
  unit_price_pkr: string;
  label: string;
}

export interface PriceCalculationResponse {
  product_id: string;
  currency: string;
  quantity: number;
  unit_price_pkr: string;
  total_amount_pkr: string;
  base_unit_price_pkr: string;
  savings_pkr: string;
  applied_tier_id: string | null;
  applied_tier_label: string;
  available_stock: number;
}

export interface ProductImage {
  id: string;
  original_filename: string;
  content_type: string;
  file_size_bytes: number;
  is_primary: boolean;
  sort_order: number;
  url: string;
}

export interface InventoryInfo {
  available_quantity: number;
  reserved_quantity: number;
  low_stock_threshold: number;
  stock_status: "IN_STOCK" | "LOW_STOCK" | "OUT_OF_STOCK";
}

export interface ProductSupplierSummary {
  id: string;
  company_name: string;
  business_type: string | null;
  city: string | null;
  country: string | null;
  verification_status: string;
}

export interface ProductDetail {
  id: string;
  supplier_id: string;
  supplier: ProductSupplierSummary;
  category_id: string;
  category_name: string;
  subcategory_id: string | null;
  subcategory_name: string | null;
  sku: string | null;
  name: string;
  description: string;
  unit_of_measure: string;
  currency: string;
  base_price_pkr: string;
  lowest_unit_price_pkr: string;
  min_order_quantity: number;
  is_active: boolean;
  is_admin_suspended: boolean;
  admin_suspension_reason: string | null;
  inventory: InventoryInfo;
  pricing_tiers: PricingTier[];
  images: ProductImage[];
  created_at: string;
  updated_at: string;
}

export interface PaginatedProductsResponse {
  items: ProductDetail[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ProductCreatePayload {
  name: string;
  description: string;
  category_id: string;
  subcategory_id?: string | null;
  sku?: string | null;
  unit_of_measure: string;
  base_price_pkr: string;
  min_order_quantity: number;
  available_quantity: number;
  low_stock_threshold: number;
  pricing_tiers: PricingTierInput[];
}

export interface ProductUpdatePayload {
  name?: string;
  description?: string;
  category_id?: string;
  subcategory_id?: string | null;
  sku?: string | null;
  unit_of_measure?: string;
  base_price_pkr?: string;
  min_order_quantity?: number;
  is_active?: boolean;
  available_quantity?: number;
  low_stock_threshold?: number;
  pricing_tiers?: PricingTierInput[];
}

export interface SupplierInventoryItem {
  product_id: string;
  name: string;
  sku: string | null;
  category_name: string;
  is_active: boolean;
  is_admin_suspended: boolean;
  base_price_pkr: string;
  available_quantity: number;
  reserved_quantity: number;
  low_stock_threshold: number;
  stock_status: "IN_STOCK" | "LOW_STOCK" | "OUT_OF_STOCK";
  updated_at: string;
}

export interface SupplierInventoryDashboard {
  metrics: {
    total_products: number;
    active_products: number;
    total_available_units: number;
    low_stock_products: number;
    out_of_stock_products: number;
  };
  items: SupplierInventoryItem[];
}

export interface PublicSupplierSummary {
  id: string;
  company_name: string;
  business_type: string | null;
  city: string | null;
  country: string | null;
  verification_status: string;
  active_products_count: number;
}

export interface PublicSupplierStorefront {
  id: string;
  company_name: string;
  business_type: string | null;
  description: string | null;
  city: string | null;
  country: string | null;
  website: string | null;
  verification_status: string;
  active_products_count: number;
  products: ProductDetail[];
}

export interface AdminCatalogOverview {
  metrics: {
    total_products: number;
    active_products: number;
    inactive_products: number;
    suspended_products: number;
    low_stock_products: number;
    out_of_stock_products: number;
    total_categories: number;
  };
  products: PaginatedProductsResponse;
}
