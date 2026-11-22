# Stage 3C Implementation Plan — Bulk Orders & Atomic Inventory Reservation

**Branch:** `stage3c-orders-inventory` (branched from verified `main` @ `37b9defb28163be39a48ed3777806c16194ab7ac`)  
**Scope:** Stage 3C (Order placement from accepted quotations, atomic inventory reservation, order history, and safe reservation release on cancellation).  
**Excluded Scope:** Stage 3D shipment/tracking updates, payment settlement/gateways, and AI features.

> **Tracked Prior Risk Notice:** GitHub Issue `#3` (`P2 — Stage 3B migration 0008 loses concurrent supplier invitations during downgrade`) remains **OPEN** and tracked. Stage 3C does not modify or silently close Issue `#3`, and migration `0008` downgrade must not be executed against live/populated data until Issue `#3` is resolved.

---

## 1. Order Lifecycle & Allowed Transitions

| Status | Meaning | Allowed Next Transitions |
|---|---|---|
| `CONFIRMED` | Order committed atomically from an `ACCEPTED` quotation with inventory reserved (when catalog-backed). | `CANCELLED` (by owning Buyer or owning Supplier) |
| `CANCELLED` | Terminal cancelled state; reserved inventory atomically released back to `available_quantity`. | *(None — terminal)* |

- **Accepted Quotation → Order (1:1 max):** Enforced via `UNIQUE (quotation_id)` on `orders`. Only `Quotation.status == 'ACCEPTED'` can be converted into an order.
- **Immutability:** `ordered_quantity`, `unit_price_pkr`, `total_price_pkr`, `currency`, `delivery_lead_time_days`, `product_id`, `supplier_id`, and product snapshots are copied strictly server-side from the `ACCEPTED` quotation; client-supplied price/quantity/total fields are rejected with HTTP `422` (`extra="forbid"`).
- **Order Cancellation & Reservation Release:** Only `CONFIRMED` orders may be cancelled. Cancellation transitions `status: CONFIRMED → CANCELLED` and `reservation_status: RESERVED → RELEASED`, restoring `available_quantity += order.reserved_quantity` and `reserved_quantity -= order.reserved_quantity` atomically. Re-cancelling a `CANCELLED` order returns HTTP `409 Conflict` and never releases inventory twice.

---

## 2. Inventory Semantics & Documented Multi-Supplier Policy

- **Stage 2 Semantics Preserved:**
  - `inventory_records.available_quantity` = unreserved units available for catalog discovery, MOQ availability checks, and new orders (`>= 0`).
  - `inventory_records.reserved_quantity` = units actively reserved by `CONFIRMED` bulk orders (`>= 0`).
  - Total capacity check: `available_quantity + reserved_quantity <= 100_000_000` prevents integer overflow when suppliers adjust stock or orders release stock.
  - Suppliers cannot modify `reserved_quantity` directly (`extra="forbid"` -> `422`); supplier stock updates acquire `Product` → `InventoryRecord` `FOR UPDATE` locks so reserved units can never be overwritten or bypassed.
- **Product-Owning Supplier Orders (`quotation.supplier_id == product.supplier_id`):**
  - Requires active, non-admin-suspended product (`product.is_admin_suspended == False`) and sufficient `available_quantity >= quotation.quoted_quantity`.
  - Atomically decrements `available_quantity` and increments `reserved_quantity` inside the same database transaction as inserting the `Order` (`reservation_status = 'RESERVED'`).
  - Insufficient stock rolls back cleanly and returns HTTP `409 Conflict` with zero partial records.
- **Invited Competing Supplier Orders (`quotation.supplier_id != product.supplier_id`):**
  - Because `inventory_records` is 1:1 with `Product` (owned by `product.supplier_id`), an invited competing supplier's fulfillment does **not** decrement the primary supplier's catalog inventory.
  - Such orders commit cleanly with `inventory_record_id = NULL`, `reserved_quantity = 0`, and `reservation_status = 'NOT_APPLICABLE'`, preventing cross-tenant inventory corruption while keeping Stage 3B multi-supplier accepted quotations orderable.

---

## 3. Concurrency Control, Deterministic Lock Ordering & Idempotency

### Global Lock Order (Deadlock-Free)
1. `Product` (supplier product/inventory updates)
2. `Quotation` (`SELECT ... FOR UPDATE` on order creation)
3. `Order` (`SELECT ... FOR UPDATE` on order cancellation)
4. `InventoryRecord` (`SELECT ... FOR UPDATE` on reservation, release, and supplier stock edits)

- Owner-scoped non-locking pre-checks return `404`/`403` before acquiring locks so unauthorized tenants cannot stall another tenant's transaction.
- **Idempotency & Safe Retries:**
  - Optional `Idempotency-Key` header (1–128 printable non-control characters) backed by partial unique index `ix_orders_buyer_idempotency_key` on `(buyer_id, idempotency_key) WHERE idempotency_key IS NOT NULL`.
  - Retrying `POST /buyer/quotations/{id}/orders` with the same `Idempotency-Key` for the same quotation returns HTTP `200 OK` with the existing order without reserving stock again.
  - Reusing an `Idempotency-Key` for a different quotation returns HTTP `409 Conflict`.
  - Submitting a second request for an already-ordered quotation without a matching key returns HTTP `409 Conflict`.

---

## 4. Database Schema, API Contracts & Frontend Screens

- **Migration:** `backend/alembic/versions/0009_stage3c_orders.py` (`down_revision = "0008_stage3b_multi_supplier"`). Pure SQL/DDL compatible with online, offline (`--sql`), and non-public schemas; `downgrade()` releases any `RESERVED` order quantities back to `inventory_records` before dropping `orders`.
- **API Endpoints:**
  - Buyer: `POST /api/v1/buyer/quotations/{quotation_id}/orders`, `GET /api/v1/buyer/orders`, `GET /api/v1/buyer/orders/{order_id}`, `POST /api/v1/buyer/orders/{order_id}/cancel`
  - Supplier: `GET /api/v1/supplier/orders`, `GET /api/v1/supplier/orders/{order_id}`, `POST /api/v1/supplier/orders/{order_id}/cancel` (+ existing `/api/v1/supplier/inventory` & `/api/v1/supplier/products/{id}/inventory`)
  - Admin: `GET /api/v1/admin/orders` (read-only platform overview)
- **Frontend:**
  - `BuyerQuotationsPage`: **Place Order** inline confirmation on `ACCEPTED` quotations (or **View Order** link once ordered) with automatic `Idempotency-Key`.
  - `BuyerOrdersPage` (`/buyer/orders`) & `SupplierOrdersPage` (`/supplier/orders`): status filtering, pagination, stale-response guards, reservation badges, per-order cancellation with `409` conflict protection.
  - `SupplierInventoryPage`: visible `Reserved` stock column alongside `Available` stock.
