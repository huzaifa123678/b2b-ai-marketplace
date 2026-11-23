# Stage 3D — Order Tracking & Fulfillment Lifecycle Plan

**Branch:** `stage3d-stage4-dashboards`  
**Base Commit (`main`):** `980c4c09f0952cff418e6f21c7ab3558c2d47d64` (Stage 3C merged via PR #5)  
**Methodology:** Spec-Driven Development + Strict TDD (Red → Green → Refactor)

---

## 1. Scope & Business Goals

Stage 3D extends Stage 3C bulk orders with a full, auditable B2B fulfillment and shipment tracking workflow while preserving every Stage 3C commercial snapshot, reservation, concurrency, and idempotency invariant.

### Explicitly In Scope
- Deterministic fulfillment lifecycle: `CONFIRMED → PROCESSING → SHIPPED → DELIVERED`, plus terminal `CANCELLED` (from `CONFIRMED` only).
- Server-enforced transition matrix with role and tenant ownership authorization.
- Fulfillment timestamps (`processing_at`, `shipped_at`, `delivered_at`) and shipment details (`carrier_name`, `tracking_number`, `shipment_notes`).
- Immutable `order_status_events` audit log table recording every transition with actor role, actor user ID, optional note, shipment metadata, and UTC timestamp.
- Order number search (`q`) and status filtering on Buyer and Supplier order list endpoints.
- Responsive Buyer & Supplier Order Tracking UI with visual milestone timeline, shipment panel, authorized counterparty contact info, audit history log, inline supplier fulfillment actions, and safe periodic refresh (polling with cleanup & stale-response protection; no WebSockets).

### Explicitly Out of Scope
- Stage 5 AI recommendations/matching, Stage 6 online payment gateways/escrow, real third-party courier webhook integrations, and WebSockets.
- Stage 3B GitHub Issue `#3` (migration `0008` downgrade concurrency defect) remains **OPEN** and untouched; no live `0008` downgrade is performed.

---

## 2. Formal State Machine & Transition Matrix

| Current Status | Permitted Next Statuses | Authorized Actor(s) | Inventory Reservation Effect |
| --- | --- | --- | --- |
| `CONFIRMED` | `PROCESSING` | Owning `SUPPLIER` only | Remains `RESERVED` (if catalog-backed) or `NOT_APPLICABLE` |
| `CONFIRMED` | `CANCELLED` | Owning `BUYER` or owning `SUPPLIER` | Atomically released back to `available_quantity` (if `RESERVED`) |
| `PROCESSING` | `SHIPPED` | Owning `SUPPLIER` only | Remains `RESERVED` (or `NOT_APPLICABLE`) |
| `SHIPPED` | `DELIVERED` | Owning `SUPPLIER` only | Remains `RESERVED` (or `NOT_APPLICABLE`) |
| `DELIVERED` | *(terminal — none)* | — | Remains `RESERVED` (or `NOT_APPLICABLE`) |
| `CANCELLED` | *(terminal — none)* | — | Already `RELEASED` (or `NOT_APPLICABLE`) |

### Strict Business Invariants
1. **No Step Skipping & No Reversals:** `CONFIRMED → SHIPPED`, `CONFIRMED → DELIVERED`, `PROCESSING → DELIVERED`, `DELIVERED → PROCESSING`, `CANCELLED → *`, and duplicate transitions (e.g., `PROCESSING → PROCESSING`) all fail with HTTP `409 Conflict`.
2. **Cancellation Cutoff:** Cancellation is permitted **only** while an order is `CONFIRMED`. Once the supplier begins fulfillment (`PROCESSING`, `SHIPPED`, or `DELIVERED`), cancellation is rejected with HTTP `409 Conflict` to protect physical fulfillment integrity.
3. **Reservation Accounting Consistency:** Reserved stock stays accounted for under `inventory_records.reserved_quantity` throughout active and completed fulfillment (`CONFIRMED`, `PROCESSING`, `SHIPPED`, `DELIVERED`). Only cancellation from `CONFIRMED` releases reserved stock. Accordingly, the aggregate reservation verification in `_cancel_order_locked` sums `Order.reserved_quantity` across all non-cancelled orders (`Order.status != 'CANCELLED'` and `Order.reservation_status == 'RESERVED'`), so cancelling one `CONFIRMED` order while a sibling order on the same SKU is `PROCESSING`/`SHIPPED`/`DELIVERED` always validates accurately.
4. **Role & Ownership Enforcement:**
   - Buyers can view their own orders (`GET /buyer/orders`, `GET /buyer/orders/{id}`) and cancel their own `CONFIRMED` orders, but **cannot** invoke supplier fulfillment endpoints (`403 Forbidden`).
   - Suppliers can only transition orders where `order.supplier_id == supplier.id`; cross-tenant attempts return `403 Forbidden` before acquiring row locks.

---

## 3. Data Model & Reversible Migration (`0010_stage3d_order_tracking`)

### 3.1 `orders` Table Additions
- Expanded `ck_orders_valid_status`: `status IN ('CONFIRMED', 'PROCESSING', 'SHIPPED', 'DELIVERED', 'CANCELLED')`.
- Nullable fulfillment columns:
  - `processing_at` (`DateTime(timezone=True)`, nullable)
  - `shipped_at` (`DateTime(timezone=True)`, nullable)
  - `delivered_at` (`DateTime(timezone=True)`, nullable)
  - `carrier_name` (`String(120)`, nullable)
  - `tracking_number` (`String(120)`, nullable)
  - `shipment_notes` (`Text`, nullable)

### 3.2 Immutable `order_status_events` Audit Table
- `id`: `UUID` primary key
- `order_id`: `UUID` FK → `orders.id` (`ON DELETE RESTRICT`), indexed
- `from_status`: `String(20)` nullable (`NULL` for initial `CONFIRMED` creation)
- `to_status`: `String(20)` non-null (`CONFIRMED`, `PROCESSING`, `SHIPPED`, `DELIVERED`, `CANCELLED`)
- `actor_role`: `String(20)` non-null (`BUYER`, `SUPPLIER`, `SYSTEM`)
- `actor_user_id`: `UUID` nullable FK → `users.id` (`ON DELETE SET NULL`)
- `note`: `Text` nullable (e.g., processing note, shipment note, delivery note, cancellation reason)
- `carrier_name`: `String(120)` nullable (captured on `SHIPPED` events)
- `tracking_number`: `String(120)` nullable (captured on `SHIPPED` events)
- `created_at`: `DateTime(timezone=True)` non-null (`server_default=func.now()`)
- Composite index: `ix_order_status_events_order_created (order_id, created_at)` for chronological audit rendering.

### 3.3 Migration Safety (`0010_stage3d_order_tracking`)
- `down_revision = "0009_stage3c_orders"`.
- Upgrade adds tracking columns, updates `ck_orders_valid_status`, creates `order_status_events`, and backfills initial `CONFIRMED` (and `CANCELLED` where applicable) audit events for pre-existing Stage 3C orders.
- Downgrade acquires `SHARE ROW EXCLUSIVE` lock on `orders` under `READ COMMITTED`, refuses downgrade atomically if any order has status outside `('CONFIRMED', 'CANCELLED')` (preventing silent data loss or partial DDL failure), then drops `order_status_events`, restores `ck_orders_valid_status`, and drops Stage 3D columns.
- Verified with zero `compare_metadata` drift, offline `--sql` mode, and `0010 → 0009 → 0010` round-trip.

---

## 4. API Contracts

### Supplier Fulfillment Endpoints (Role: `SUPPLIER`)
- `POST /api/v1/supplier/orders/{order_id}/process`
  - Optional body (`OrderProcessingRequest`, `extra="forbid"`): `{ "note": str | None (max 1000) }`
  - `CONFIRMED → PROCESSING`; sets `processing_at`, appends `OrderStatusEvent`.
- `POST /api/v1/supplier/orders/{order_id}/ship`
  - Required body (`OrderShipRequest`, `extra="forbid"`): `{ "carrier_name": str (2..120), "tracking_number": str (2..120), "shipment_notes": str | None (max 1000) }`
  - `PROCESSING → SHIPPED`; sets `shipped_at`, `carrier_name`, `tracking_number`, `shipment_notes`, appends `OrderStatusEvent`.
- `POST /api/v1/supplier/orders/{order_id}/deliver`
  - Optional body (`OrderDeliverRequest`, `extra="forbid"`): `{ "note": str | None (max 1000) }`
  - `SHIPPED → DELIVERED`; sets `delivered_at`, appends `OrderStatusEvent`.

### Enhanced Query & Detail Endpoints
- `GET /api/v1/buyer/orders?status=...&q=...&page=...&page_size=...`
- `GET /api/v1/supplier/orders?status=...&q=...&page=...&page_size=...`
  - `q` filters case-insensitively by `order_number` (and SKU/product snapshot match for usability, escaped safely for `ILIKE`).
- `OrderDetailResponse` includes:
  - Tracking timestamps (`processing_at`, `shipped_at`, `delivered_at`)
  - Shipment metadata (`carrier_name`, `tracking_number`, `shipment_notes`)
  - Authorized counterparty contact fields (`supplier_phone`, `supplier_contact_email`, `buyer_phone`)
  - Chronological `status_history: list[OrderStatusEventResponse]`

---

## 5. Concurrency & Locking Strategy

All fulfillment transitions perform a non-locking ownership pre-check (returning `403`/`404` immediately without blocking on another tenant's lock), then lock `SELECT ... FROM orders WHERE id = :id AND supplier_id = :sid FOR UPDATE`.
- Racing two `process` calls on the same `CONFIRMED` order yields exactly one `200 OK` and one `409 Conflict`.
- Racing buyer `cancel` against supplier `process` serializes cleanly on the `Order FOR UPDATE` lock: whichever commits first wins (`CANCELLED` or `PROCESSING`), and the second observes the committed state and receives `409 Conflict`.

---

## 6. Frontend Order Tracking UX

- Reusable `OrderTimeline` component showing milestone progression (`Confirmed → Processing → Shipped → Delivered`) with completed/active/upcoming visual states, UTC-formatted timestamps, and a dedicated cancelled banner when `CANCELLED`.
- `BuyerOrdersPage` and `SupplierOrdersPage`:
  - Status tabs (`All`, `Confirmed`, `Processing`, `Shipped`, `Delivered`, `Cancelled`) + search input by order number + manual Refresh button + safe 15-second background polling (cleaned up on unmount with `requestSeqRef` stale-response guards).
  - Detailed order view displaying `OrderTimeline`, shipment details card (carrier, tracking reference, dispatch/delivery timestamps, notes), authorized counterparty contact summary, and immutable audit history timeline.
  - Supplier action controls shown strictly for permitted next states (`Start Processing`, inline `Record Shipment & Mark Shipped` form with validation, `Mark Delivered`, plus `Cancel Order` only when `CONFIRMED`).
