# AI-Powered B2B E-Commerce & Supplier Marketplace

Full-stack multi-vendor B2B wholesale marketplace connecting wholesale buyers, verified suppliers, distributors, and manufacturers across Pakistan (PKR).

> **Current Milestone:** Stage 3D (Order Tracking & Fulfillment Lifecycle) + Stage 4 (Professional Buyer & Supplier Dashboards) — Submission-Ready Local Demo

## Implemented Capabilities

- **Stage 1 — Foundation, Auth & RBAC:** JWT (`HS256` with server-side `jti` revocation), `Argon2id` password hashing, strict role isolation (`BUYER`, `SUPPLIER`, `ADMIN`), buyer/supplier profiles, and structured security logging.
- **Stage 2 — Marketplace Catalog, Bulk Tier Pricing & Inventory:** Hierarchical categories, supplier product management, quantity-based PKR pricing tiers, product image uploads, stock thresholds, and admin moderation.
- **Stage 3A — Request for Quotation (RFQ):** Buyer RFQs linked to products, multi-supplier invitations, supplier incoming RFQ inbox, decline/cancel flows.
- **Stage 3B — Supplier Quotations & Buyer Comparison:** Exact-decimal PKR quotations, side-by-side RFQ quote comparison, atomic acceptance/rejection.
- **Stage 3C — Bulk Orders & Atomic Inventory Reservation:** Idempotent order placement from accepted quotations, immutable commercial snapshots, row-locked atomic stock reservation & cancellation release.
- **Stage 3D — Order Tracking & Fulfillment Lifecycle:** Formal server-side state machine (`CONFIRMED → PROCESSING → SHIPPED → DELIVERED`, terminal `CANCELLED` from `CONFIRMED` only), courier & tracking reference recording, immutable `order_status_events` audit history, order search, visual milestone timeline, and safe polling refresh.
- **Stage 4 — Professional Buyer & Supplier Dashboards:** Real PostgreSQL-backed KPI metrics, PKR order value tracking (excluding cancelled orders), low-stock inventory warnings, RFQ/quotation/order overviews, order status distribution, and 6-month trend charts.

## Technology Stack

- **Frontend:** React 19, Vite, TypeScript, Tailwind CSS
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2
- **Database:** PostgreSQL
- **Testing:** Pytest (backend), Vitest + Testing Library (frontend), Playwright Chrome (end-to-end)
- **CI:** GitHub Actions (backend Pytest, frontend Vitest + production build, live Playwright E2E)

## Project Structure

```text
b2b-ai-marketplace/
├── backend/       # FastAPI API, SQLAlchemy models, Alembic migrations, scripts, Pytest suite
├── frontend/      # React + Vite + TypeScript + Tailwind SPA, Vitest suite
├── scripts/       # Windows PowerShell/CMD local launcher helpers
├── tests/e2e/     # Playwright end-to-end real-browser tests
├── docs/          # Stage architecture plans and completion reports
├── start-dev.bat  # One-click Windows local development launcher
├── stop-dev.bat   # Cleanly stops local dev servers
├── seed-demo.bat  # Explicit, idempotent local demo data seeder
├── .env.example   # Environment variable template
└── README.md
```

## Quick Start — Windows Submission Demo (Recommended)

### 1. Configure Environment Files
1. Copy `.env.example` to `.env` and fill in your local PostgreSQL credentials (`DATABASE_URL` pointing to `b2b_ai_marketplace_dev`, `TEST_DATABASE_URL` pointing to `b2b_ai_marketplace_test`) and a strong `JWT_SECRET_KEY` (≥ 32 chars).
2. Create a local gitignored `.env.demo.local` file in the repository root defining the synthetic demo accounts (never commit real passwords):
   ```dotenv
   DEMO_ADMIN_EMAIL=admin.demo@nexusb2b.local
   DEMO_ADMIN_PASSWORD=<ChooseStrongAdminPass123!>
   DEMO_BUYER_EMAIL=buyer.demo@nexusb2b.local
   DEMO_BUYER_PASSWORD=<ChooseStrongBuyerPass123!>
   DEMO_SUPPLIER_EMAIL=supplier.demo@nexusb2b.local
   DEMO_SUPPLIER_PASSWORD=<ChooseStrongSupplierPass123!>
   DEMO_SUPPLIER2_EMAIL=supplier2.demo@nexusb2b.local
   DEMO_SUPPLIER2_PASSWORD=<ChooseStrongSupplier2Pass123!>
   ```

### 2. Install Dependencies (One-Time)
```powershell
# Backend
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
cd ..

# Frontend
cd frontend
npm install
cd ..
```

### 3. Seed Realistic Demo Data (Idempotent)
Double-click `seed-demo.bat` or run:
```powershell
.\seed-demo.bat
```
This runs `alembic upgrade head` on your development database (`b2b_ai_marketplace_dev`, refusing production or test DBs) and idempotently seeds:
- 4 demo accounts (Admin, Buyer `PakBuild Procurement Pvt Ltd`, Supplier 1 `Indus Industrial & IT Supply`, Supplier 2 `Faisalabad Loom & Packaging Works`)
- 6 B2B products with bulk pricing tiers, generated product images, and a low-stock steel SKU (`IND-STL-004`)
- 7 RFQs, 6 Quotations, and 5 Bulk Orders across **all 5 lifecycle stages** (`CONFIRMED`, `PROCESSING`, `SHIPPED`, `DELIVERED`, `CANCELLED`) with balanced inventory reservations and chronological `order_status_events` audit logs.

### 4. Launch Backend & Frontend Together
Double-click `start-dev.bat` or run:
```powershell
.\start-dev.bat
```
- **Frontend SPA:** `http://localhost:5173`
- **Backend API:** `http://localhost:8000/api/v1`
- **Swagger / OpenAPI Docs:** `http://localhost:8000/docs`

To stop both servers cleanly:
```powershell
.\stop-dev.bat
```

### 5. Resetting Demo Data
To reset the local development database (`b2b_ai_marketplace_dev`) back to a fresh demo state, truncate application tables in PostgreSQL (or recreate the dev DB), then re-run `.\seed-demo.bat`.

## Manual Local Setup

```powershell
# Backend
cd backend
.\.venv\Scripts\Activate.ps1
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-proxy-headers
# Or use the authoritative launcher module (enforces proxy_headers=False):
# python -m app.server --host 127.0.0.1 --port 8000 --reload

# Frontend (second terminal)
cd frontend
npm run dev
```

## Running Automated Verification Suites

- **Backend (Pytest on isolated `TEST_DATABASE_URL`):**
  ```powershell
  cd backend
  .\.venv\Scripts\pytest -q
  ```
- **Frontend (Vitest & Production TypeScript/Vite Build):**
  ```powershell
  cd frontend
  npm test -- --run
  npm run build
  ```
- **End-to-End (Playwright Chrome):**
  ```powershell
  cd tests/e2e
  npx playwright test --workers=1
  ```

## Known Tracked Risks

- **GitHub Issue #3 (OPEN):** Stage 3B migration `0008_stage3b_multi_supplier` downgrade concurrency window on concurrent invitation writes. Do not execute `0008` downgrade against live data; tracked separately for resolution.
