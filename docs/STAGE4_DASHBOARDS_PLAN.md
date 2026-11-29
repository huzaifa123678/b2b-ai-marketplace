# Stage 4 — Professional Buyer & Supplier Dashboards Plan

**Branch:** `stage3d-stage4-dashboards`  
**Base Commit (`main`):** `980c4c09f0952cff418e6f21c7ab3558c2d47d64`  
**Methodology:** Spec-Driven Development + Strict TDD (Red → Green → Refactor)

---

## 1. Scope & Design Principles

Stage 4 transforms the Buyer and Supplier dashboards from Stage 1 profile placeholders (with hardcoded zero counters) into real, database-backed B2B procurement and fulfillment command centers.

### Core Engineering Guarantees
1. **100% Real Database Metrics:** Every KPI counter, PKR monetary total, status breakdown, monthly trend, low-stock warning, and recent activity row is computed directly from PostgreSQL via efficient SQL aggregation (`COUNT`, `SUM`, `GROUP BY`, `DATE_TRUNC` / Python month bucketing over bounded DB aggregates) with zero N+1 queries.
2. **Strict Tenant Isolation & RBAC:**
   - `GET /api/v1/buyer/dashboard` (`BUYER` only) scopes every RFQ, quotation, and order metric strictly to `buyer_profile.id`.
   - `GET /api/v1/supplier/dashboard` (`SUPPLIER` only) scopes every product, inventory, RFQ opportunity, quotation, and order metric strictly to `supplier_profile.id`.
   - Cross-role access continues returning `403 Forbidden`.
3. **Full Backward Compatibility:** All existing Stage 1/2 response keys (`profile_completion_percent`, `available_suppliers_count`, `total_placed_orders`, `pending_orders`, `completed_orders`, `received_quotations`, `verification_status`, `registered_buyers_count`, `total_listed_products`, `pending_quotations`, `total_received_orders`) remain intact with real live values, while Stage 4 adds rich KPI fields, overview lists, and analytics arrays.
4. **Accurate Monetary Valuation:** Order values are summed from immutable `orders.total_price_pkr` snapshots using `Decimal` precision quantized to 2 decimal places (`PKR`). Cancelled orders are excluded from confirmed/active order value so revenue/spend metrics are never inflated.

---

## 2. Buyer Dashboard (`GET /api/v1/buyer/dashboard`, `/buyer/dashboard`)

### 2.1 KPI Metrics (`BuyerDashboardMetrics`)
- **Backward-compatible fields (now live DB values):**
  - `profile_completion_percent`: profile completeness %
  - `available_suppliers_count`: total registered suppliers
  - `total_placed_orders`: all orders placed by this buyer (all statuses)
  - `pending_orders`: orders in progress (`CONFIRMED`, `PROCESSING`, `SHIPPED`)
  - `completed_orders`: `DELIVERED` orders
  - `received_quotations`: total quotations received across buyer's RFQs
- **New Stage 4 KPI fields:**
  - `total_rfqs`: total RFQs created by this buyer
  - `active_rfqs`: RFQs in `OPEN` or `QUOTED` status
  - `orders_in_progress`: count of `CONFIRMED` + `PROCESSING` + `SHIPPED` orders
  - `delivered_orders`: count of `DELIVERED` orders
  - `cancelled_orders`: count of `CANCELLED` orders
  - `total_order_value_pkr`: sum of `total_price_pkr` across all non-cancelled orders (`CONFIRMED`, `PROCESSING`, `SHIPPED`, `DELIVERED`)

### 2.2 Dashboard Overview Sections & Analytics
- **A. RFQ Overview (`recent_rfqs`, up to 5 latest):** `id`, `rfq_number`, `product_name_snapshot`, `requested_quantity`, `unit_of_measure_snapshot`, `status`, `quotation_count`, `created_at`. Direct links to `/buyer/rfqs`.
- **B. Quotations Overview (`recent_quotations`, up to 5 latest):** `id`, `quotation_number`, `rfq_id`, `rfq_number`, `supplier_company_name`, `product_name_snapshot`, `quoted_quantity`, `total_price_pkr`, `delivery_lead_time_days`, `status`, `created_at`. Direct links to `/buyer/quotations`.
- **C. Order Overview (`recent_orders`, up to 5 latest):** `id`, `order_number`, `product_name_snapshot`, `supplier_company_name`, `ordered_quantity`, `unit_of_measure_snapshot`, `total_price_pkr`, `status`, `carrier_name`, `tracking_number`, `created_at`, `updated_at`. Inline mini timeline progress preview + direct links to `/buyer/orders/:id`.
- **D. Quick Actions:** Browse Products (`/products`), Create RFQ (`/products`), View Quotations (`/buyer/quotations`), Track Orders (`/buyer/orders`).
- **E. Analytics:**
  - `order_status_distribution`: exact counts for `CONFIRMED`, `PROCESSING`, `SHIPPED`, `DELIVERED`, `CANCELLED` rendered as a crisp interactive/visual horizontal distribution breakdown.
  - `monthly_order_trends`: last 6 calendar months (`month` e.g. `2026-11`, `label` e.g. `Nov 2026`, `order_count`, `order_value_pkr` excluding cancelled) rendered as a clean responsive bar chart with clear empty state when zero orders exist.

---

## 3. Supplier Dashboard (`GET /api/v1/supplier/dashboard`, `/supplier/dashboard`)

### 3.1 KPI Metrics (`SupplierDashboardMetrics`)
- **Backward-compatible fields (now live DB values):**
  - `profile_completion_percent`: profile completeness %
  - `verification_status`: supplier verification status
  - `registered_buyers_count`: total registered buyers
  - `total_listed_products`: total products owned by this supplier
  - `pending_quotations`: quotations submitted by this supplier currently in `SUBMITTED` status
  - `total_received_orders`: total orders received by this supplier (all statuses)
- **New Stage 4 KPI fields:**
  - `active_listings_count`: products with `is_active = True` and `is_admin_suspended = False`
  - `available_inventory_units`: sum of `inventory_records.available_quantity` across supplier's products
  - `reserved_inventory_units`: sum of `inventory_records.reserved_quantity` across supplier's products
  - `low_stock_products_count`: products where `available_quantity <= low_stock_threshold`
  - `rfqs_received_count`: distinct RFQs where supplier is either direct product owner or invited via `rfq_invited_suppliers`
  - `pending_rfqs_count`: actionable incoming RFQs (`OPEN` or `QUOTED`) where supplier has not yet submitted a quotation
  - `quotations_submitted_count`: total quotations submitted by this supplier
  - `quotations_accepted_count`: total `ACCEPTED` quotations by this supplier
  - `orders_requiring_action`: count of `CONFIRMED` + `PROCESSING` orders needing supplier fulfillment action
  - `delivered_orders`: count of `DELIVERED` orders
  - `cancelled_orders`: count of `CANCELLED` orders
  - `confirmed_order_value_pkr`: sum of `total_price_pkr` across all non-cancelled orders (`CONFIRMED`, `PROCESSING`, `SHIPPED`, `DELIVERED`)

### 3.2 Dashboard Overview Sections & Analytics
- **A. Product & Inventory Performance (`recent_products`, up to 5; `low_stock_alerts`, up to 5):** product name, SKU, active/suspended status, `available_quantity`, `reserved_quantity`, `low_stock_threshold`, `is_low_stock`, `base_price_pkr`. Direct links to `/supplier/products` and `/supplier/inventory`.
- **B. RFQ Opportunities (`rfq_opportunities`, up to 5 latest open/quoted incoming RFQs):** `id`, `rfq_number`, `buyer_company_name`, `product_name_snapshot`, `requested_quantity`, `unit_of_measure_snapshot`, `delivery_city`, `status`, `has_submitted_quotation`, `created_at`. Direct links to `/supplier/rfqs`.
- **C. Quotation Performance (`recent_quotations`, up to 5 latest):** quotation number, buyer company, product snapshot, total PKR, status, lead time, created timestamp, plus summary counts (Submitted / Accepted / Pending).
- **D. Incoming Orders (`recent_orders`, up to 5 latest):** order number, buyer company, product snapshot, quantity, PKR total, status, shipment tracking reference, action-needed badge, and direct links to `/supplier/orders/:id`.
- **E. Quick Actions:** Add Product (`/supplier/products`), Manage Inventory (`/supplier/inventory`), View Incoming RFQs (`/supplier/rfqs`), Manage Quotations (`/supplier/quotations`), Process Orders (`/supplier/orders`).
- **F. Analytics:**
  - `order_status_distribution`: exact counts across all 5 order statuses.
  - `monthly_order_trends`: last 6 calendar months (`month`, `label`, `order_count`, `order_value_pkr` excluding cancelled).

---

## 4. UI/UX & Engineering Quality Standards

- Modern enterprise SaaS visual hierarchy matching the existing Tailwind slate/indigo/emerald/amber palette: crisp KPI summary grid, status pill system, clean tabular overviews, inline timeline previews, SVG/CSS data bars (lightweight, responsive, accessible, zero heavy charting bundle overhead), and graceful loading, error-with-retry, and zero-data empty states.
- Clean responsive breakpoints from desktop (`xl` / `lg`) down to tablet (`md`) and mobile (`sm`).
- Dedicated frontend Vitest tests validating KPI rendering, loading/empty/error states, order tracking timeline, supplier fulfillment actions, and deep links, plus full Playwright real-browser end-to-end verification.
